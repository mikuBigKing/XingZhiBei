"""
WSGI config for chronic_disease project.
"""
import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chronic_disease.settings')
application = get_wsgi_application()