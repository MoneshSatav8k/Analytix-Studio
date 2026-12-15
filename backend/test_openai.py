from pathlib import Path
from dotenv import dotenv_values
from openai import OpenAI

env_path = Path(__file__).resolve().parent / "app" / ".env"

config = dotenv_values(env_path)

print("Env path:", env_path)
print("Keys found:", "OPENAI_API_KEY" in config)

api_key = config["OPENAI_API_KEY"]
model = config.get("OPENAI_MODEL") or "gpt-6.1-sol"

print("API key loaded:", bool(api_key))
print("API key length:", len(api_key))
print("Model:", model)

client = OpenAI(api_key=api_key)

response = client.responses.create(
    model=model,
    input="Reply only with: Analytix OpenAI connection successful"
)

print(response.output_text)

