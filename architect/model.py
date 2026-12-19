import json
import logging
import urllib.request
from .config import SETTINGS

LOG = logging.getLogger("architect.model")

class ModelProvider:
    """Optional OpenAI-compatible chat completion provider. No key is required for local Ollama."""
    def __init__(self):
        self.base = SETTINGS.model_base_url
        self.name = SETTINGS.model_name
        self.key = SETTINGS.model_api_key

    @property
    def connected(self):
        return bool(self.base)

    def complete(self, system: str, prompt: str, timeout: int = 90):
        if not self.connected:
            return None
        payload = json.dumps({
            "model": self.name,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.25
        }).encode()
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        request = urllib.request.Request(self.base + "/chat/completions", data=payload, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read())
            return data["choices"][0]["message"]["content"].strip()
        except Exception as exc:
            LOG.warning("Model provider unavailable: %s", exc)
            return None
