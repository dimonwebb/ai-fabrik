from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    openai_api_key: str = Field(alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4.1-mini", alias="OPENAI_MODEL")
    max_pm_iterations: int = Field(default=4, alias="MAX_PM_ITERATIONS")

    postgres_host: str = Field(default="127.0.0.1", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5434, alias="POSTGRES_PORT")
    postgres_user: str = Field(default="fabrik", alias="POSTGRES_USER")
    postgres_password: str = Field(default="fabrik", alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="fabrik", alias="POSTGRES_DB")

    redis_host: str = Field(default="127.0.0.1", alias="REDIS_HOST")
    redis_port: int = Field(default=6379, alias="REDIS_PORT")
    redis_password: str = Field(default="", alias="REDIS_PASSWORD")

    app_host: str = Field(default="0.0.0.0", alias="APP_HOST")
    app_port: int = Field(default=8080, alias="APP_PORT")

    workspace_root: str = Field(default="/tmp/fabrik-workspaces", alias="WORKSPACE_ROOT")
    upload_root: str = Field(default="/tmp/fabrik-uploads", alias="UPLOAD_ROOT")

    gitlab_api_url: str = Field(default="http://gitlab:8929/api/v4", alias="GITLAB_API_URL")
    gitlab_private_token: str = Field(default="", alias="GITLAB_PRIVATE_TOKEN")
    gitlab_project_id: str = Field(default="", alias="GITLAB_PROJECT_ID")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/0"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
