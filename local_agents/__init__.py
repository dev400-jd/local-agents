"""Agenten mit Pydantic AI: lokal mit Ollama, auf Wunsch mit freigegebenem Cloud-Modell (llm.py)."""

import os

# Das Startbanner von Pydantic AI wuerde die Agentenausgabe ueberlagern.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
