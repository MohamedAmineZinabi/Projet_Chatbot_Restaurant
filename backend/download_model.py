"""Télécharge le modèle d'embeddings par défaut pendant la construction de l'image."""

from fastembed import TextEmbedding

from config import Settings

TextEmbedding(Settings.model_fields["embedding_model"].default)
