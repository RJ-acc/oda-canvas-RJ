#guardrails.py

from typing import Dict, Any, Tuple, List

def build_guardrails_block(guardrails: dict | None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not guardrails:
        return [], {}
    
    guardrails_list = []
    model_params = {}
    
    #Handle model parameters ,will be moved later from guardrails
    if "maxTokens" in guardrails and guardrails["maxTokens"] is not None:
        model_params["max_tokens"] = guardrails["maxTokens"]
    
    if "temperature" in guardrails and guardrails["temperature"] is not None:
        model_params["temperature"] = guardrails["temperature"]
    
    #Handle piiConfidenceThreshold for backward compatibility
    if "piiConfidenceThreshold" in guardrails and guardrails["piiConfidenceThreshold"] is not None:
        guardrails_list.append({
            "guardrail_name": "presidio-pii-default",
            "litellm_params": {
                "guardrail": "presidio",
                "mode": "pre_call",
                "confidence_threshold": guardrails["piiConfidenceThreshold"],
                "pii_entities_config": {
                    "CREDIT_CARD": "MASK",
                    "PHONE_NUMBER": "MASK",
                    "EMAIL_ADDRESS": "MASK",
                    "PERSON": "MASK",
                    "LOCATION": "MASK",
                    "DATE_TIME": "MASK",
                    "NRP": "MASK",
                    "MEDICAL_LICENSE": "MASK",
                    "URL": "MASK",
                }
            }
        })
    
    #Handle new guardrails definitions format
    definitions = guardrails.get("definitions", [])
    for definition in definitions:
        guardrail_config = build_guardrail_definition(definition)
        if guardrail_config:
            guardrails_list.append(guardrail_config)
    
    return guardrails_list, model_params

def build_guardrail_definition(definition: dict) -> Dict[str, Any] | None:
    provider = definition.get("provider", "").lower()
    name = definition.get("name", f"{provider}-guard")
    modes = definition.get("mode", ["pre_call"])
    
    #Ensure modes is a list
    if isinstance(modes, str):
        modes = [modes]
    
    #Handle different providers
    if provider == "presidio":
        return build_presidio_guardrail(name, definition, modes)
    elif provider == "aporia":
        return build_aporia_guardrail(name, definition, modes)
    elif provider == "bedrock":
        return build_bedrock_guardrail(name, definition, modes)
    elif provider == "lakera":
        return build_lakera_guardrail(name, definition, modes)
    else:
        return None

def build_presidio_guardrail(name: str, definition: dict, modes: List[str]) -> Dict[str, Any]:
    action = definition.get("action", "MASK")
    confidence_threshold = definition.get("confidenceThreshold", 0.6)
    entities = definition.get("entities", {})
    
    #Default entities if none specified
    if not entities:
        entities = {
            "CREDIT_CARD": action,
            "PHONE_NUMBER": action,
            "EMAIL_ADDRESS": action,
            "PERSON": action,
            "LOCATION": action,
            "DATE_TIME": action,
            "NRP": action,
            "MEDICAL_LICENSE": action,
            "URL": action,
        }
    
    #Build configuration for each mode
    configs = []
    for mode in modes:
        config = {
            "guardrail_name": f"{name}-{mode}" if len(modes) > 1 else name,
            "litellm_params": {
                "guardrail": "presidio",
                "mode": mode,
                "default_on": True, #check for this later as guardrail applied on all after this.
                "fail_open": "true", #check for later as not good because if guardrail pod fail this will allow request to continue
                "confidence_threshold": confidence_threshold,
                "pii_entities_config": entities
            }
        }
        configs.append(config)

    return configs[0] if len(configs) == 1 else configs[0]

def build_aporia_guardrail(name: str, definition: dict, modes: List[str]) -> Dict[str, Any]:
    #Aporia-specific configuration
    return {
        "guardrail_name": name,
        "litellm_params": {
            "guardrail": "aporia",
            "mode": modes[0],
            "api_key": "os.environ/APORIA_API_KEY",
            "project_id": definition.get("projectId", "default"),
        }
    }

def build_bedrock_guardrail(name: str, definition: dict, modes: List[str]) -> Dict[str, Any]:
    return {
        "guardrail_name": name,
        "litellm_params": {
            "guardrail": "bedrock",
            "mode": modes[0],
            "guardrail_id": definition.get("guardrailId", ""),
            "guardrail_version": definition.get("version", "DRAFT"),
        }
    }

def build_lakera_guardrail(name: str, definition: dict, modes: List[str]) -> Dict[str, Any]:
    return {
        "guardrail_name": name,
        "litellm_params": {
            "guardrail": "lakera",
            "mode": modes[0],
            "api_key": "os.environ/LAKERA_API_KEY",
            "categories": definition.get("categories", ["pii", "toxic"]),
        }
    }

def should_deploy_presidio(guardrails: dict | None) -> bool:
    #Check if Presidio services should be deployed.
    if not guardrails:
        return False
    
    #Check legacy format
    if guardrails.get("piiConfidenceThreshold") is not None:
        return True
    
    #Check new format
    definitions = guardrails.get("definitions", [])
    for definition in definitions:
        if definition.get("provider", "").lower() == "presidio":
            return True
    
    return False
