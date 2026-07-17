from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    database_url: str
    secret_key: str
    deepseek_api_key: str = ""
    api_base_url: str = "https://api.siliconflow.cn/v1"
    chat_model: str = "deepseek-ai/DeepSeek-V3"
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    system_prompt: str = ""
    environment: str = "development"
    daily_signals_key: str = ""
    daily_signals_device_key: str = ""

    auth_cookie_name: str = "sora_session"
    auth_cookie_secure: bool = True
    auth_cookie_samesite: str = "lax"
    auth_session_days: int = 30
    auth_allow_registration: bool = False
    auth_auto_verify_registration: bool = False
    auth_login_max_failures: int = 8
    auth_login_window_minutes: int = 15

    class Config:
        env_file = ".env"

settings = Settings()
