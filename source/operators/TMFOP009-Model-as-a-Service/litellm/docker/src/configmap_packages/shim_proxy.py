#!/usr/bin/env python3
"""
Shim proxy sidecar — intercepts requests before they reach LiteLLM.

Why this exists:
    The open-source version of LiteLLM does not support:
      1. Automatic default-model injection — if a client sends a request without
         a 'model' field, LiteLLM returns an error. The shim picks the highest-
         priority model from the loaded config and injects it transparently.
      2. Per-request metadata enrichment — LiteLLM OSS cannot extract client_id
         from a JWT and attach it to request metadata automatically. The shim
         decodes the Bearer token (without signature verification) and injects
         {"clientId": <azp|clientId|client_id>} into the request metadata so
         downstream callbacks and observability tools receive it.

    These two behaviours are always active; they are not configurable via the
    ModelGatewayService CRD — they are required for correct operation.
"""

import os
import json
import yaml
import jwt
import asyncio
from typing import Dict, Any, Optional
from aiohttp import web, ClientSession
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("shim-proxy")

class ShimProxy:
    def __init__(self):
        self.litellm_url = "http://localhost:4000"
        self.default_model = self.load_default_model()
        self.session: Optional[ClientSession] = None
        
    def load_default_model(self) -> Optional[str]:
        #Load the highest priority model from LiteLLM config
        config_path = "/etc/litellm/config.yaml"
        try:
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            model_list = config.get("model_list", [])
            if model_list:
                # Return first model (highest priority)
                default = model_list[0].get("model_name")
                logger.info(f"Loaded default model: {default}")
                return default
        except Exception as e:
            logger.warning(f"Could not load default model from config: {e}")
        
        #Fallback to environment variable
        return os.getenv("DEFAULT_MODEL")
    
    def extract_client_id(self, auth_header: str) -> Optional[str]:
        #Extract client_id from JWT token without validation
        if not auth_header or not auth_header.startswith("Bearer "):
            return None
        
        try:
            token = auth_header.split(" ", 1)[1]
            # Decode without verification - just extract claims
            payload = jwt.decode(token, options={"verify_signature": False})
            
            # Try different claim names for client_id
            client_id = (
                payload.get("azp") or           # Keycloak standard
                payload.get("clientId") or      # Alternative
                payload.get("client_id")        # Alternative
            )
            
            if client_id:
                logger.debug(f"Extracted client_id: {client_id}")
            
            return client_id
        except Exception as e:
            logger.debug(f"Could not extract client_id from JWT: {e}")
            return None
    
    def process_request_body(self, body: Dict[str, Any], auth_header: str) -> Dict[str, Any]:
        #Apply shim transformations to request body
        modified = False
        
        #Add default model incase not present
        if "model" not in body and self.default_model:
            body["model"] = self.default_model
            logger.info(f"Added default model: {self.default_model}")
            modified = True
        
        #Add client_id to metadata incase not
        if "metadata" not in body:
            client_id = self.extract_client_id(auth_header)
            if client_id:
                body["metadata"] = {"clientId": client_id}
                logger.info(f"Added metadata with clientId: {client_id}")
                modified = True
        
        if modified:
            logger.debug(f"Modified request body: {json.dumps(body)[:500]}...")
        
        return body
    
    async def handle_request(self, request: web.Request) -> web.Response:
        #Handle incoming requests and proxy to LiteLLM
        
        #Initialize session if needed
        if not self.session:
            self.session = ClientSession()
        
        try:
            #Build target URL
            target_url = f"{self.litellm_url}{request.path_qs}"
            
            #Process body for POST requests to chat/completions
            body_data = None
            if request.method == "POST" and "/chat/completions" in request.path:
                try:
                    #Read and parse request body
                    raw_body = await request.read()
                    body_json = json.loads(raw_body) if raw_body else {}
                    
                    #Apply transformations
                    auth_header = request.headers.get("Authorization", "")
                    body_json = self.process_request_body(body_json, auth_header)
                    
                    #Convert back to bytes
                    body_data = json.dumps(body_json).encode()
                except json.JSONDecodeError as e:
                    logger.error(f"Invalid JSON in request: {e}")
                    return web.Response(
                        text=json.dumps({"error": "Invalid JSON in request body"}),
                        status=400,
                        content_type="application/json"
                    )
            else:
                #For non-chat requests, pass body as-is
                body_data = await request.read()
            
            #Prepare headers (remove hop-by-hop headers)
            headers = {k: v for k, v in request.headers.items()
                      if k.lower() not in ('host', 'connection', 'keep-alive', 
                                          'transfer-encoding', 'upgrade')}
            
            #Update content-length if body was modified
            if body_data is not None:
                headers['Content-Length'] = str(len(body_data))
            
            #Make request to LiteLLM
            async with self.session.request(
                method=request.method,
                url=target_url,
                headers=headers,
                data=body_data,
                allow_redirects=False
            ) as response:
                # Read response
                response_body = await response.read()
                
                #Return response to client
                return web.Response(
                    body=response_body,
                    status=response.status,
                    headers={k: v for k, v in response.headers.items()
                            if k.lower() not in ('connection', 'transfer-encoding')}
                )
                
        except Exception as e:
            logger.error(f"Proxy error: {e}")
            return web.Response(
                text=json.dumps({"error": f"Proxy error: {str(e)}"}),
                status=500,
                content_type="application/json"
            )
    
    async def health_check(self, request: web.Request) -> web.Response:
        #Health check endpoint
        return web.Response(text="OK", status=200)
    
    async def cleanup(self, app):
        #Cleanup on shutdown
        if self.session:
            await self.session.close()

async def create_app():
    #Create the aiohttp application
    proxy = ShimProxy()
    app = web.Application()
    
    #Add routes
    app.router.add_route('*', '/health', proxy.health_check)
    app.router.add_route('*', '/ready', proxy.health_check)
    app.router.add_route('*', '/{path:.*}', proxy.handle_request)
    
    #Add cleanup handler
    app.on_cleanup.append(proxy.cleanup)
    
    return app

def main():
    #Entry point
    port = int(os.getenv("SHIM_PORT", "8080"))
    host = os.getenv("SHIM_HOST", "0.0.0.0")
    
    logger.info(f"Starting shim proxy on {host}:{port}")
    logger.info(f"Proxying to LiteLLM at http://localhost:4000")
    
    app = asyncio.get_event_loop().run_until_complete(create_app())
    web.run_app(app, host=host, port=port, access_log=logger)

if __name__ == "__main__":
    main()
