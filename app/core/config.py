from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "ParkingLagbe?"
    database_url: str = "mysql+pymysql://root:@localhost:3306/parkinglagbe?charset=utf8mb4"
    secret_key: str = "dev-only-change-me"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    # External APIs (filled per member in .env)
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    plate_recognizer_token: str = ""
    sslcommerz_store_id: str = ""
    sslcommerz_store_password: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
