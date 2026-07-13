from django.apps import AppConfig
# Investigate on how to make google sign in setup automatic and not via adding in manually

class AipoAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'aipo_app'
