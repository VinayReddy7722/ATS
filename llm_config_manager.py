"""
LLM Configuration Manager
Reads llm_config.properties and provides LLM instances based on configuration
Supports: Ollama Local and Hugging Face only
"""
import os
import logging
from pathlib import Path

# Configure logger to use root logger's handlers (propagate to parent loggers)
logger = logging.getLogger(__name__)
# Ensure propagation is enabled (default is True, but explicitly set it)
logger.propagate = True
# Set logger level to INFO to ensure all INFO messages are captured
logger.setLevel(logging.INFO)

# Flag to suppress duplicate init logs on second get_llm() call
_llm_initialized = False


class LLMConfig:
    """Manages LLM configuration from properties file"""
    
    def __init__(self, config_file='llm_config.properties'):
        self.config_file = config_file
        self.config = {}
        self.load_config()
    
    def load_config(self):
        """Load configuration from properties file"""
        config_path = Path(__file__).parent / self.config_file
        
        if not config_path.exists():
            logger.warning(f"Config file not found: {config_path}. Using defaults.")
            self._set_defaults()
            return
        
        try:
            with open(config_path, 'r') as f:
                for line in f:
                    line = line.strip()
                    # Skip comments and empty lines
                    if not line or line.startswith('#'):
                        continue
                    
                    # Parse key=value pairs
                    if '=' in line:
                        key, value = line.split('=', 1)
                        self.config[key.strip()] = value.strip()
            
            logger.info(f"Loaded LLM configuration from {config_path}")
            logger.info(f"LLM Provider: {self.get_provider()}")
        
        except Exception as e:
            logger.error(f"Error loading config file: {e}")
            self._set_defaults()
    
    def _set_defaults(self):
        """Set default configuration values"""
        self.config = {
            'llm.provider': 'ollama_local',
            'ollama.local.base_url': 'https://llm.mlopssol.ca',
            'ollama.local.model': 'mistral:latest',
            'llm.timeout': '300',
            'llm.max_retries': '3'
        }
    
    def get_provider(self):
        """Get configured LLM provider"""
        return self.config.get('llm.provider', 'ollama_local')
    
    def get_llm(self):
        """
        Get LLM instance based on configuration
        Returns: LLM instance (Ollama or HuggingFace)
        """
        provider = self.get_provider()
        
        if provider == 'huggingface':
            return self._get_huggingface_llm()
        elif provider == 'ollama_local':
            return self._get_ollama_local_llm()
        else:
            logger.warning(f"Unknown provider: {provider}. Using ollama_local as fallback.")
            return self._get_ollama_local_llm()
    
    def _get_huggingface_llm(self):
        """Get Hugging Face LLM instance using new API endpoint"""
        try:
            # Try new langchain-huggingface package first (recommended)
            try:
                from langchain_huggingface import HuggingFaceEndpoint
                
                api_key = self.config.get('huggingface.api_key', '').strip()
                model = self.config.get('huggingface.model', '').strip()
                
                # Check API key
                if not api_key or api_key.upper() == 'YOUR_HUGGINGFACE_API_KEY_HERE':
                    # Try environment variable
                    api_key = os.environ.get('HUGGINGFACE_API_KEY', '').strip()
                
                if not api_key or api_key.upper() == 'YOUR_HUGGINGFACE_API_KEY_HERE':
                    error_msg = (
                        "❌ Hugging Face API key not configured!\n"
                        "Please edit llm_config.properties and add your API key:\n"
                        "  huggingface.api_key=hf_your_actual_key_here\n\n"
                        "Get your key from: https://huggingface.co/settings/tokens\n"
                        "Or set environment variable: HUGGINGFACE_API_KEY"
                    )
                    logger.error(error_msg)
                    raise ValueError(error_msg)
                
                # Check model
                if not model or model.upper() == 'YOUR_MODEL_HERE':
                    error_msg = (
                        "❌ Hugging Face model not configured!\n"
                        "Please edit llm_config.properties and specify a model:\n"
                        "  huggingface.model=mistralai/Mistral-7B-Instruct-v0.2"
                    )
                    logger.error(error_msg)
                    raise ValueError(error_msg)
                
                logger.info(f"Initializing Hugging Face LLM with NEW API endpoint and model: {model}")
                
                # Use new HuggingFaceEndpoint with new router endpoint
                return HuggingFaceEndpoint(
                    repo_id=model,
                    huggingfacehub_api_token=api_key,
                    temperature=0.7,
                    max_new_tokens=2048,
                    timeout=300
                )
            
            except ImportError:
                # Fallback to old langchain_community (will fail with 410 error)
                logger.warning("langchain-huggingface not installed, falling back to deprecated HuggingFaceHub")
                from langchain_community.llms import HuggingFaceHub
                
                api_key = self.config.get('huggingface.api_key', '').strip()
                model = self.config.get('huggingface.model', '').strip()
                
                # Check API key
                if not api_key or api_key.upper() == 'YOUR_HUGGINGFACE_API_KEY_HERE':
                    # Try environment variable
                    api_key = os.environ.get('HUGGINGFACE_API_KEY', '').strip()
                
                if not api_key or api_key.upper() == 'YOUR_HUGGINGFACE_API_KEY_HERE':
                    error_msg = (
                        "❌ Hugging Face API key not configured!\n"
                        "Please edit llm_config.properties and add your API key:\n"
                        "  huggingface.api_key=hf_your_actual_key_here\n\n"
                        "Get your key from: https://huggingface.co/settings/tokens\n"
                        "Or set environment variable: HUGGINGFACE_API_KEY"
                    )
                    logger.error(error_msg)
                    raise ValueError(error_msg)
                
                # Check model
                if not model or model.upper() == 'YOUR_MODEL_HERE':
                    error_msg = (
                        "❌ Hugging Face model not configured!\n"
                        "Please edit llm_config.properties and specify a model:\n"
                        "  huggingface.model=mistralai/Mistral-7B-Instruct-v0.2"
                    )
                    logger.error(error_msg)
                    raise ValueError(error_msg)
                
                logger.warning(f"Using DEPRECATED HuggingFaceHub - this may fail with 410 error. Install: pip install langchain-huggingface")
                
                return HuggingFaceHub(
                    repo_id=model,
                    huggingfacehub_api_token=api_key,
                    model_kwargs={
                        "temperature": 0.7,
                        "max_length": 2048
                    }
                )
        
        except ImportError as ie:
            error_msg = (
                "❌ HuggingFace package not available!\n"
                "Install it with: pip install langchain-huggingface"
            )
            logger.error(error_msg)
            raise ImportError(error_msg)
        except ValueError:
            # Re-raise ValueError with our custom message
            raise
        except Exception as e:
            logger.error(f"Error initializing Hugging Face LLM: {e}")
            raise
    
    def _get_ollama_local_llm(self):
        """Get Ollama Local LLM instance with JSON format enforcement and automatic failover"""
        global _llm_initialized
        import requests
        
        # Get URLs from config - support multiple URLs for failover
        primary_url = self.config.get('ollama.local.base_url', 'https://llm.mlopssol.ca')
        backup_url = self.config.get('ollama.local.backup_url', '')
        primary_model = self.config.get('ollama.local.model', 'llama3.1:8b-instruct-q4_K_M')
        # Fallback model to use with the backup URL (different server may host a different model)
        fallback_model = self.config.get('ollama.local.fallback_model', 'gemma3:4b')
        
        # Build list of (url, model) pairs to try in order
        urls_to_try = [(primary_url, primary_model)]
        if backup_url:
            urls_to_try.append((backup_url, fallback_model))
        
        # Try each URL in sequence
        last_error = None
        for url_index, (base_url, model) in enumerate(urls_to_try, 1):
            try:
                if not _llm_initialized:
                    logger.info(f"Attempting to connect to Ollama server {url_index}/{len(urls_to_try)}: {base_url} (model: {model})")

                # Test connection first with a simple health check
                try:
                    response = requests.get(f"{base_url}/api/tags", timeout=5)
                    if response.status_code == 200:
                        if not _llm_initialized:
                            logger.info(f"✓ Ollama server {url_index} is responding: {base_url}")
                    else:
                        logger.warning(f"✗ Ollama server {url_index} returned status {response.status_code}: {base_url}")
                        continue
                except requests.exceptions.RequestException as conn_err:
                    logger.warning(f"✗ Ollama server {url_index} connection failed: {base_url} - {conn_err}")
                    last_error = conn_err
                    continue
                
                # Try new langchain-ollama package first (recommended)
                try:
                    from langchain_ollama import OllamaLLM
                    
                    if not _llm_initialized:
                        logger.info(f"Initializing Ollama Local LLM: {base_url} with model: {model}")
                        logger.info("ENABLED: JSON format enforcement for structured output")
                    
                    llm = OllamaLLM(
                        base_url=base_url,
                        model=model,
                        format='json',  # Force JSON output - prevents hallucinated formats
                        temperature=0.1  # Lower temperature for more deterministic output
                    )
                    
                    if not _llm_initialized:
                        logger.info(f"✓ Successfully initialized Ollama LLM using server {url_index}: {base_url} with model: {model}")
                    _llm_initialized = True
                    return llm
                    
                except ImportError:
                    # Fallback to old import
                    from langchain_community.llms.ollama import Ollama
                    
                    if not _llm_initialized:
                        logger.info(f"Initializing Ollama Local LLM (legacy): {base_url} with model: {model}")
                        logger.info("ENABLED: JSON format enforcement for structured output")
                    
                    llm = Ollama(
                        base_url=base_url,
                        model=model,
                        format='json',  # Force JSON output - prevents hallucinated formats
                        temperature=0.1  # Lower temperature for more deterministic output
                    )
                    
                    if not _llm_initialized:
                        logger.info(f"✓ Successfully initialized Ollama LLM using server {url_index}: {base_url} with model: {model}")
                    _llm_initialized = True
                    return llm
                    
            except Exception as e:
                logger.warning(f"Failed to initialize Ollama with server {url_index} ({base_url}): {e}")
                last_error = e
                continue
        
        # All URLs failed
        error_msg = f"Failed to connect to any Ollama server. Tried {len(urls_to_try)} URL(s): {', '.join(urls_to_try)}"
        logger.error(error_msg)
        if last_error:
            logger.error(f"Last error: {last_error}")
        raise ConnectionError(error_msg)
    
    def get_timeout(self):
        """Get configured timeout in seconds"""
        return int(self.config.get('llm.timeout', '300'))
    
    def get_max_retries(self):
        """Get configured max retries"""
        return int(self.config.get('llm.max_retries', '3'))


# Global instance
_llm_config = None


def get_llm_config():
    """Get global LLM config instance"""
    global _llm_config
    if _llm_config is None:
        _llm_config = LLMConfig()
    return _llm_config


def get_llm():
    """Get configured LLM instance"""
    config = get_llm_config()
    return config.get_llm()


if __name__ == "__main__":
    # Test configuration
    logging.basicConfig(level=logging.INFO)
    
    config = LLMConfig()
    print(f"Provider: {config.get_provider()}")
    print(f"Timeout: {config.get_timeout()}s")
    print(f"Max Retries: {config.get_max_retries()}")
    
    try:
        llm = config.get_llm()
        print(f"LLM initialized successfully: {type(llm).__name__}")
    except Exception as e:
        print(f"Error initializing LLM: {e}")
