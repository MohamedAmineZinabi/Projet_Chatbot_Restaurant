import os

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-0123456789abcdef")
os.environ.setdefault("DB_PASSWORD", "unused")
os.environ.setdefault("GROQ_API_KEY", "test-only-not-a-real-key")
# Les tests n'appellent jamais le vrai Gemini.
os.environ["GEMINI_API_KEY"] = ""
