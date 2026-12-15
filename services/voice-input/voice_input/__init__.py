"""Local Pipecat voice input worker."""
import os
import certifi
# Python.org macOS installs can lack a system CA path. Keep certificate validation
# enabled and use the locked certifi CA bundle, respecting an explicit override.
os.environ.setdefault('SSL_CERT_FILE',certifi.where())
os.environ.setdefault('REQUESTS_CA_BUNDLE',certifi.where())
os.environ['PIPECAT_SMART_TURN_LOG_DATA']='0'
