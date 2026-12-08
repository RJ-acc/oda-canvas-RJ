#models.py

from typing import Dict, Any
from collections import OrderedDict
import re  

def env_key_for(model_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", model_name.upper())
    return f"{safe}_KEY"

PROVIDER_ENV_CONFIG = {
    "groq": {
        "env_var": "GROQ_API_KEY",
        "include_in_params": False  # remember for these models litellm will require env directly
    },
    "anthropic": {
        "env_var": "ANTHROPIC_API_KEY", 
        "include_in_params": False  
    },
    "cohere": {
        "env_var": "COHERE_API_KEY",
        "include_in_params": False
    },
    "replicate": {
        "env_var": "REPLICATE_API_KEY",
        "include_in_params": False
    },
    "huggingface": {
        "env_var": "HUGGINGFACE_API_KEY",
        "include_in_params": False
    },
    #Providers that can use custom env vars
    "openai": {
        "env_var": "OPENAI_API_KEY",
        "include_in_params": True
    },
    "google": {
        "env_var": "GOOGLE_API_KEY",
        "include_in_params": True
    },
    "vertex": {
        "env_var": None,
        "include_in_params": True
    },
    "azure": {
        "env_var": None,
        "include_in_params": True
    },
    "mistral": {
        "env_var": "MISTRAL_API_KEY",
        "include_in_params": False 
    }
}

# Models that do not support the temperature parameter
# OpenAI o-series reasoning models always use temperature=1 internally
# Anthropic claude-3-7 / claude-4 extended-thinking variants require temperature=1
# Google Gemini thinking-exp models do not accept temperature
NO_TEMPERATURE_MODELS = {
    # OpenAI reasoning models
    "o1", "o1-mini", "o1-preview", "o1-pro",
    "o3", "o3-mini", "o4-mini",
    # Anthropic extended-thinking models
    "claude-3-7-sonnet-20250219",
    # Google Gemini thinking / experimental models
    "gemini-2.0-flash-thinking-exp",
    "gemini-2.0-flash-thinking-exp-01-21",
    "gemini-2.5-pro-exp-03-25",
    # Google Gemini 3 Pro
    "gemini-3-pro",
}

def supports_temperature(model_name: str) -> bool:
    """Return False for models that reject the temperature parameter."""
    return model_name.lower() not in NO_TEMPERATURE_MODELS

def get_env_key_for_provider(provider: str, model_name: str) -> str:
    #Get the environment variable name for a provider/model combination
    provider = provider.lower()
    config = PROVIDER_ENV_CONFIG.get(provider, {})
    
    #Use provider-specific env var if defined
    if config.get("env_var"):
        return config["env_var"]
    
    #otherwise using model-specific env var
    return env_key_for(model_name)

def should_include_api_key_in_params(provider: str) -> bool:
    provider = provider.lower()
    config = PROVIDER_ENV_CONFIG.get(provider, {})
    return config.get("include_in_params", True)

def vertex_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    return OrderedDict({
        "model_name": model["name"],
        "litellm_params": OrderedDict({
            "model": f"vertex_ai/{model['name']}",
            "vertex_project": model.get("project", ""),
            "vertex_location": model.get("location", "us-central1"),
            "api_key": f"{{{{env.{env_key}}}}}"
        })
    })

def azure_openai_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    return {
        "model_name": model["name"],
        "litellm_params": {
            "provider": "azure",
            "deployment_name": model["name"],
            "api_key": f"{{{{env.{env_key}}}}}",
            "api_base": model.get("endpoint"),
            "api_version": model.get("version"),
        },
    }

def selfhost_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    return {
        "model_name": model["name"],
        "litellm_params": {
            "model": model["name"],
            "api_key": f"{{{{env.{env_key}}}}}",
            "api_base": model["endpoint"],
        },
    }

def openai_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    block = {
        "model_name": model["name"],
        "litellm_params": {
            "provider": "openai",
            "model": model["name"],
        },
    }
    
    if should_include_api_key_in_params("openai"):
        block["litellm_params"]["api_key"] = f"{{{{env.{env_key}}}}}"
    
    return block

def mistral_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    block = {
        "model_name": model["name"],
        "litellm_params": {
            "model": f"mistral/{model['name']}",
        },
    }
    
    if should_include_api_key_in_params("mistral"):
        block["litellm_params"]["api_key"] = f"{{{{env.{env_key}}}}}"
    
    return block

def groq_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    block = {
        "model_name": model["name"],
        "litellm_params": {
            "model": f"groq/{model['name']}",
        },
    }

    if should_include_api_key_in_params("groq"):
        block["litellm_params"]["api_key"] = f"{{{{env.{env_key}}}}}"
    
    return block


def cohere_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    block = {
        "model_name": model["name"],
        "litellm_params": {
            "model": f"cohere/{model['name']}",
        },
    }

    if should_include_api_key_in_params("cohere"):
        block["litellm_params"]["api_key"] = f"{{{{env.{env_key}}}}}"

    return block

def anthropic_block(model: Dict[str, Any], env_key: str) -> Dict[str, Any]:
    # ANTHROPIC_API_KEY is read directly from env by litellm; no need to embed in params
    block = {
        "model_name": model["name"],
        "litellm_params": {
            "model": f"anthropic/{model['name']}",
        },
    }

    if should_include_api_key_in_params("anthropic"):
        block["litellm_params"]["api_key"] = f"{{{{env.{env_key}}}}}"

    return block

PROVIDERS: Dict[str, callable] = {
    "openai": openai_block,
    "anthropic": anthropic_block,
    "google": vertex_block,
    "vertex": vertex_block,
    "azure": azure_openai_block,
    "selfhost": selfhost_block,
    "ollama": selfhost_block,
    "mistral": mistral_block,
    "cohere": cohere_block,
    "groq": groq_block,
}
