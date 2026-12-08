#callbacks.py

import os
import jwt
import json
from typing import Dict, Any
from litellm.integrations.custom_logger import CustomLogger

class LangfuseMetadataInjector(CustomLogger):

    
    def log_pre_api_call(self, model: str, messages: list, kwargs: dict):

        try:
            user_info = kwargs.get("user_api_key_dict", {})
            
            #Extract component_id from headers if available
            headers = (kwargs.get("additional_args") or {}).get("headers") or {}
            component_id = self.extract_component_id(headers)
            

            existing_metadata = kwargs.get("metadata", {})
            
            #Build Langfuse-specific metadata structure
            langfuse_metadata = {
                "trace_user_id": user_info.get("user_id", "unknown"),
                "session_id": existing_metadata.get("session_id") or f"session-{user_info.get('user_id', 'unknown')}",
                "tags": self.build_tags(user_info, existing_metadata),
                
                #Custom metadata for specific loggin purpose 
                "auth_type": user_info.get("auth_type", "unknown"),
                "client_id": user_info.get("client_id", component_id),
                "username": user_info.get("username", "unknown"),
                "component_id": component_id,
                "environment": os.getenv("ENVIRONMENT", "production"),
                "namespace": os.getenv("POD_NAMESPACE", "ai-gateway"),
            }

            if user_info.get("jwt_sub"):
                langfuse_metadata.update({
                    "jwt_sub": user_info.get("jwt_sub"),
                    "jwt_iss": user_info.get("jwt_iss"),
                    "jwt_aud": user_info.get("jwt_aud")
                })
            
            #Preserve any additional custom metadata from request
            for k, v in existing_metadata.items():
                if k not in ["trace_user_id", "session_id", "tags"]:
                    langfuse_metadata[k] = v
            
            #Set metadata at request level for Langfuse
            kwargs["metadata"] = langfuse_metadata
            

            litellm_params = kwargs.setdefault("litellm_params", {})
            litellm_params["metadata"] = langfuse_metadata

            kwargs["request_data"] = kwargs.get("request_data", {})
            kwargs["request_data"]["metadata"] = langfuse_metadata
            
            print(f"[LangfuseMetadataInjector] Injected metadata: {json.dumps(langfuse_metadata, indent=2)}")
            
        except Exception as e:
            print(f"[LangfuseMetadataInjector] Error: {e}")
            import traceback
            traceback.print_exc()
    
    def extract_component_id(self, headers: Dict[str, str]) -> str:

        #Check custom header 
        component_id = headers.get("x-oda-component-id")
        if component_id:
            return component_id
        
        # extract from JWT
        auth = headers.get("Authorization") or headers.get("authorization") or ""
        if auth.startswith("Bearer "):
            try:
                token = auth.split(" ", 1)[1]
                payload = jwt.decode(token, options={"verify_signature": False})
                return payload.get("azp") or payload.get("client_id") or "unknown"
            except:
                pass
        
        # Check for master key
        if headers.get("x-litellm-api-key"):
            return "master-key"
        
        return "unknown"
    
    def build_tags(self, user_info: dict, existing_metadata: dict) -> list:
        tags = existing_metadata.get("tags", []) if isinstance(existing_metadata.get("tags"), list) else []
        
        # Add auth type as tag
        auth_type = user_info.get("auth_type", "unknown")
        tags.append(f"auth:{auth_type}")
        
        #Add client as tag if available
        client_id = user_info.get("client_id")
        if client_id and client_id != "unknown":
            tags.append(f"client:{client_id}")
        
        #Add environment
        env = os.getenv("ENVIRONMENT", "production")
        tags.append(f"env:{env}")
        
        seen = set()
        unique_tags = []
        for tag in tags:
            if tag not in seen:
                seen.add(tag)
                unique_tags.append(tag)
        
        return unique_tags
    
    def log_success_event(self, kwargs, response_obj, start_time, end_time):
        try:
            metadata = kwargs.get("metadata", {})
            if metadata:
                print(f"[LangfuseMetadataInjector] Success - Trace User: {metadata.get('trace_user_id')}, Session: {metadata.get('session_id')}")
        except Exception as e:
            print(f"[LangfuseMetadataInjector] Success logging error: {e}")
    
    def log_failure_event(self, kwargs, response_obj, start_time, end_time):
        try:
            metadata = kwargs.get("metadata", {})
            if metadata:
                print(f"[LangfuseMetadataInjector] Failure - Trace User: {metadata.get('trace_user_id')}, Session: {metadata.get('session_id')}")
        except Exception as e:
            print(f"[LangfuseMetadataInjector] Failure logging error: {e}")

#Create  instance
proxy_handler_instance = LangfuseMetadataInjector()
