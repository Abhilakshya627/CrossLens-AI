
import base64
import json
import math
import os

import requests


class OllamaClient:

    def __init__(
        self,
        model=None,
        base_url=None,
        embedding_model=None,
        timeout=300,
        think=None,
        vision_model=None
    ):

        self.model = model or os.getenv("OLLAMA_MODEL", "qwen3.5:4b")

        self.base_url = (
            base_url or os.getenv(
                "OLLAMA_BASE_URL",
                "http://localhost:11434"
            )
        ).rstrip("/")

        self.chat_url = f"{self.base_url}/api/chat"
        self.embedding_url = f"{self.base_url}/api/embed"
        self.embedding_model = embedding_model or os.getenv(
            "OLLAMA_EMBEDDING_MODEL",
            "nomic-embed-text"
        )
        self.vision_model = vision_model or os.getenv(
            "OLLAMA_VISION_MODEL"
        ) or self.model
        self.timeout = timeout
        if think is None and self.model.casefold().startswith("qwen3"):
            configured_think = os.getenv("OLLAMA_THINK", "false").strip().casefold()
            if configured_think not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                raise ValueError("OLLAMA_THINK must be a boolean value")
            self.think = configured_think in {"true", "1", "yes", "on"}
        else:
            self.think = think

    def generate_json(self, system_prompt, user_prompt, *, messages=None):

        payload = {

            "model": self.model,

            "messages": messages or [

                {
                    "role": "system",
                    "content": system_prompt
                },

                {
                    "role": "user",
                    "content": user_prompt
                }

            ],

            "stream": False,

            "format": "json",

            "keep_alive": "10m",

            "options": {

                "temperature": 0.1,

                "num_ctx": 8192

            }

        }
        if self.think is not None:
            payload["think"] = self.think

        try:

            response = requests.post(
                self.chat_url,
                json=payload,
                timeout=self.timeout
            )

            response.raise_for_status()

            result = response.json()

            content = result["message"]["content"]

            return json.loads(content)

        except requests.exceptions.ConnectionError:

            raise RuntimeError(
                "Cannot connect to Ollama. "
                "Make sure Ollama is running."
            )

        except requests.exceptions.Timeout:

            raise RuntimeError(
                "Ollama request timed out."
            )

        except requests.exceptions.RequestException as error:

            raise RuntimeError(
                f"Ollama API error: {error}"
            )

        except (KeyError, ValueError) as error:

            raise RuntimeError(
                f"Invalid JSON response from model: {error}"
            )

    def embed(self, texts):
        if isinstance(texts, str):
            texts = [texts]
        if not texts:
            return []

        try:
            response = requests.post(
                self.embedding_url,
                json={
                    "model": self.embedding_model,
                    "input": texts
                },
                timeout=self.timeout
            )
            response.raise_for_status()
            payload = response.json()
            embeddings = payload.get("embeddings")
            if embeddings is None and payload.get("embedding") is not None:
                embeddings = [payload["embedding"]]
            if not isinstance(embeddings, list) or len(embeddings) != len(texts):
                raise ValueError("Ollama returned an unexpected embedding count")

            validated = []
            for vector in embeddings:
                if not isinstance(vector, list) or not vector:
                    raise ValueError("Ollama returned an empty embedding")
                values = [float(value) for value in vector]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError("Ollama returned a non-finite embedding value")
                validated.append(values)
            return validated
        except requests.exceptions.ConnectionError as error:
            raise RuntimeError("Cannot connect to Ollama for embeddings.") from error
        except requests.exceptions.Timeout as error:
            raise RuntimeError("Ollama embedding request timed out.") from error
        except requests.exceptions.RequestException as error:
            raise RuntimeError(f"Ollama embedding API error: {error}") from error
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError(f"Invalid embedding response from Ollama: {error}") from error

    def analyze_image(self, image_bytes, prompt="Describe the contents of this image in detail.", model=None):
        if not image_bytes:
            raise ValueError("Image bytes cannot be empty.")
        if not prompt or not isinstance(prompt, str):
            raise ValueError("A non-empty prompt is required for image analysis.")

        target_model = model or self.vision_model or self.model
        b64_image = base64.b64encode(image_bytes).decode("ascii")

        payload = {
            "model": target_model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [b64_image]
                }
            ],
            "stream": False,
            "options": {
                "temperature": 0.2
            }
        }
        if self.think is not None and target_model.casefold().startswith("qwen3"):
            payload["think"] = self.think

        try:
            response = requests.post(
                self.chat_url,
                json=payload,
                timeout=self.timeout
            )
            # If specified model is not found in Ollama, automatically retry with self.model
            if response.status_code == 404 and target_model != self.model:
                payload["model"] = self.model
                target_model = self.model
                response = requests.post(
                    self.chat_url,
                    json=payload,
                    timeout=self.timeout
                )

            response.raise_for_status()
            result = response.json()
            content = result.get("message", {}).get("content", "")
            if not content:
                raise RuntimeError("Vision model returned an empty description.")
            return {
                "model": target_model,
                "prompt": prompt,
                "analysis": content.strip()
            }
        except requests.exceptions.ConnectionError as error:
            raise RuntimeError(
                f"Cannot connect to Ollama for vision analysis ({target_model}). Make sure Ollama is running."
            ) from error
        except requests.exceptions.Timeout as error:
            raise RuntimeError(
                f"Vision analysis request timed out for model {target_model}."
            ) from error
        except requests.exceptions.RequestException as error:
            raise RuntimeError(
                f"Ollama vision analysis error ({target_model}): {error}"
            ) from error

    def check_connection(self):

        response = requests.get(
            f"{self.base_url}/api/tags",
            timeout=15
        )

        response.raise_for_status()

        models = [
            model["name"]
            for model in response.json().get("models", [])
        ]

        if not any(
            name == self.model
            or name.split(":")[0] == self.model.split(":")[0]
            for name in models
        ):

            raise RuntimeError(
                f"Model {self.model} not found. "
                f"Available models: {models}"
            )

        return models
