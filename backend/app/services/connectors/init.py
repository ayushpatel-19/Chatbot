# # connectors/__init__.py
# #
# # FIX: This file was named __init.py__ (wrong) instead of __init__.py (correct).
# # Python never recognised the connectors directory as a package.
# # Any `from app.services.connectors import ...` was silently broken.
# #
# # TO APPLY:
# #   1. Delete backend/app/services/connectors/__init.py__
# #   2. Create backend/app/services/connectors/__init__.py  (this file)

# from app.services.connectors.registry import connector_registry

# __all__ = ["connector_registry"]
