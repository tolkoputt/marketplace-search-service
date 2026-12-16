from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    postgres_host: str
    postgres_database_name: str
    postgres_password: str
    postgres_port: int
    postgres_username: str

    kafka_bootstrap_servers: str = Field(
        default="localhost:9092",
        validation_alias=AliasChoices("KAFKA_BOOTSTRAP_SERVERS", "KAFKA_BROKERS"),
    )
    kafka_topic_ads: str = Field(
        default="ads",
        validation_alias=AliasChoices("KAFKA_TOPIC_ADS", "KAFKA_TOPIC_MARKETPLACE_ADS"),
    )
    kafka_consumer_group: str = "search-service"
    ad_service_url: str = "http://localhost:8002"

    @property
    def database_url(self) -> str:
        return f"postgresql+asyncpg://{self.postgres_username}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_database_name}"
