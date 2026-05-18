# # connectors/api_connectors.py
# """
# API & Web Connectors:
# REST API, GraphQL, SOAP, Web Scraping, Salesforce, Stripe, Open Data Portals
# """
# from __future__ import annotations

# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)
# CATEGORY = "api"


# # ── REST API ──────────────────────────────────────────────────────────────────

# class RESTAPIConnector(BaseConnector):
#     source_type    = "rest_api"
#     display_name   = "REST API"
#     category       = CATEGORY
#     description    = "Any REST / HTTP API endpoint"
#     icon           = "🌐"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "API URL"},
#         {"name": "auth_token", "type": "password", "label": "Bearer Token (optional)"},
#         {"name": "api_key",    "type": "text",     "label": "API Key Header (optional)"},
#         {"name": "headers",    "type": "textarea", "label": 'Headers JSON (optional)', "placeholder": '{"X-Api-Key": "..."}'},
#         {"name": "params",     "type": "textarea", "label": "Query Params JSON (optional)"},
#         {"name": "body",       "type": "textarea", "label": "POST Body JSON (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import json

#             headers = cfg.headers or {}
#             if cfg.auth_token:
#                 headers["Authorization"] = f"Bearer {cfg.auth_token}"
#             if cfg.api_key:
#                 headers["X-API-Key"] = cfg.api_key

#             # #61 — SSRF protection: block internal/loopback addresses.
#             # Disabling follow_redirects prevents credential forwarding to redirect targets.
#             import ipaddress as _ipa, urllib.parse as _up
#             _parsed_url = _up.urlparse(cfg.url or "")
#             _hostname   = (_parsed_url.hostname or "").lower()
#             _SSRF_BLOCKED = {"localhost", "127.0.0.1", "0.0.0.0", "169.254.169.254", "::1"}
#             if _hostname in _SSRF_BLOCKED:
#                 return self.err(f"URL '{_hostname}' is blocked (SSRF protection)", cfg)
#             try:
#                 _ip = _ipa.ip_address(_hostname)
#                 if _ip.is_private or _ip.is_loopback or _ip.is_link_local:
#                     return self.err("Private/internal IP addresses are not allowed", cfg)
#             except ValueError:
#                 pass  # domain name — allowed

#             params = cfg.params
#             if isinstance(params, str):
#                 params = json.loads(params)

#             body = cfg.body
#             if isinstance(body, str):
#                 body = json.loads(body)

#             async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
#                 if body:
#                     resp = await client.post(cfg.url, json=body, headers=headers, params=params)
#                 else:
#                     resp = await client.get(cfg.url, headers=headers, params=params)

#             resp.raise_for_status()
#             data = resp.json()
#             df   = self.safe_df(data)
#             return self.ok(df.fillna(""), cfg, status_code=resp.status_code)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── GraphQL ───────────────────────────────────────────────────────────────────

# class GraphQLConnector(BaseConnector):
#     source_type    = "graphql"
#     display_name   = "GraphQL API"
#     category       = CATEGORY
#     description    = "GraphQL endpoint — executes a query"
#     icon           = "🔮"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",          "type": "text",     "label": "GraphQL Endpoint URL"},
#         {"name": "auth_token",   "type": "password", "label": "Bearer Token (optional)"},
#         {"name": "graphql_query","type": "textarea", "label": "GraphQL Query"},
#         {"name": "params",       "type": "textarea", "label": "Variables JSON (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import json
#             headers = {"Content-Type": "application/json"}
#             if cfg.auth_token:
#                 headers["Authorization"] = f"Bearer {cfg.auth_token}"

#             variables = cfg.params or {}
#             if isinstance(variables, str):
#                 variables = json.loads(variables)

#             payload = {"query": cfg.graphql_query, "variables": variables}
#             async with httpx.AsyncClient(timeout=30) as client:
#                 resp = await client.post(cfg.url, json=payload, headers=headers)

#             resp.raise_for_status()
#             data = resp.json()

#             if "errors" in data:
#                 return self.err(str(data["errors"]), cfg)

#             # Flatten data
#             gql_data = data.get("data", data)
#             df = self.safe_df(list(gql_data.values())[0] if isinstance(gql_data, dict) else gql_data)
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── SOAP ──────────────────────────────────────────────────────────────────────

# class SOAPConnector(BaseConnector):
#     source_type    = "soap"
#     display_name   = "SOAP API"
#     category       = CATEGORY
#     description    = "SOAP/WSDL web service"
#     icon           = "🛁"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "WSDL URL"},
#         {"name": "query",      "type": "text",     "label": "Operation Name"},
#         {"name": "params",     "type": "textarea", "label": "Parameters JSON"},
#         {"name": "username",   "type": "text",     "label": "Username (optional)"},
#         {"name": "password",   "type": "password", "label": "Password (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from zeep import Client
#             from zeep.wsse.username import UsernameToken
#             import json

#             wsse   = UsernameToken(cfg.username, cfg.password) if cfg.username else None
#             client = Client(cfg.url, wsse=wsse)

#             params = cfg.params or {}
#             if isinstance(params, str):
#                 params = json.loads(params)

#             op     = getattr(client.service, cfg.query)
#             result = op(**params)

#             if hasattr(result, "__dict__"):
#                 data = dict(result)
#             else:
#                 data = {"result": str(result)}

#             df = self.safe_df(data)
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("zeep not installed. Run: pip install zeep", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Web Scraping ──────────────────────────────────────────────────────────────

# class WebScrapingConnector(BaseConnector):
#     source_type    = "web_scraping"
#     display_name   = "Web Scraping"
#     category       = CATEGORY
#     description    = "Scrape HTML tables or elements from a URL"
#     icon           = "🕷️"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",          "type": "text", "label": "URL"},
#         {"name": "css_selector", "type": "text", "label": "CSS Selector (optional)", "placeholder": "table, .data-grid"},
#         {"name": "max_pages",    "type": "number", "label": "Max Pages", "placeholder": "1"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             from bs4 import BeautifulSoup

#             async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
#                 resp = await client.get(cfg.url, headers={"User-Agent": "Mozilla/5.0"})
#             resp.raise_for_status()

#             soup = BeautifulSoup(resp.text, "html.parser")

#             # Try HTML tables first
#             tables = pd.read_html(resp.text)
#             if tables:
#                 df = pd.concat(tables, ignore_index=True).fillna("")
#                 return self.ok(df, cfg)

#             # CSS selector fallback
#             if cfg.css_selector:
#                 elements = soup.select(cfg.css_selector)
#                 records  = [{"text": el.get_text(strip=True), "html": str(el)} for el in elements]
#                 return self.ok(pd.DataFrame(records), cfg)

#             # Full text fallback
#             paragraphs = [p.get_text(strip=True) for p in soup.find_all(["p", "li", "td", "th"]) if p.get_text(strip=True)]
#             records    = [{"index": i, "content": p} for i, p in enumerate(paragraphs)]
#             return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("httpx or beautifulsoup4 not installed. Run: pip install httpx beautifulsoup4 lxml", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Salesforce ────────────────────────────────────────────────────────────────

# class SalesforceConnector(BaseConnector):
#     source_type    = "salesforce"
#     display_name   = "Salesforce"
#     category       = CATEGORY
#     description    = "Salesforce CRM — query via SOQL"
#     icon           = "☁️"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "api_key",    "type": "text",     "label": "Security Token"},
#         {"name": "query",      "type": "textarea", "label": "SOQL Query", "placeholder": "SELECT Id, Name FROM Account LIMIT 100"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from simple_salesforce import Salesforce
#             sf      = Salesforce(username=cfg.username, password=cfg.password,
#                                  security_token=cfg.api_key or "")
#             soql    = cfg.query or "SELECT Id, Name FROM Account LIMIT 100"
#             result  = sf.query_all(soql)
#             records = result.get("records", [])
#             for r in records:
#                 r.pop("attributes", None)
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("simple-salesforce not installed. Run: pip install simple-salesforce", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Stripe ────────────────────────────────────────────────────────────────────

# class StripeConnector(BaseConnector):
#     source_type    = "stripe"
#     display_name   = "Stripe"
#     category       = CATEGORY
#     description    = "Stripe payments — charges, customers, invoices"
#     icon           = "💳"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",  "type": "password", "label": "Stripe Secret Key"},
#         {"name": "query",    "type": "text",     "label": "Object Type", "placeholder": "charges, customers, invoices, subscriptions"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import stripe
#             stripe.api_key = cfg.api_key
#             obj_type       = cfg.query or "charges"
#             resource       = getattr(stripe, obj_type.capitalize(), None)
#             if not resource:
#                 return self.err(f"Unknown Stripe object: {obj_type}", cfg)
#             items   = resource.list(limit=100).auto_paging_iter()
#             records = [dict(item) for item in items]
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("stripe not installed. Run: pip install stripe", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Open Data Portals ─────────────────────────────────────────────────────────

# class OpenDataPortalConnector(BaseConnector):
#     source_type    = "open_data"
#     display_name   = "Open Data Portal"
#     category       = CATEGORY
#     description    = "Government / public open data APIs (CKAN, Socrata, etc.)"
#     icon           = "🌍"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url", "type": "text", "label": "Dataset API URL or Resource URL"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         # Delegate to REST API
#         rest = RESTAPIConnector()
#         return await rest.connect(cfg)


# # ── News API ──────────────────────────────────────────────────────────────────

# class NewsAPIConnector(BaseConnector):
#     source_type    = "news_api"
#     display_name   = "News API"
#     category       = CATEGORY
#     description    = "NewsAPI.org — headlines and articles"
#     icon           = "📰"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key", "type": "password", "label": "NewsAPI Key"},
#         {"name": "query",   "type": "text",     "label": "Search Query"},
#         {"name": "params",  "type": "textarea", "label": "Extra Params JSON (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import json
#             params = {"q": cfg.query or "technology", "apiKey": cfg.api_key, "pageSize": 100}
#             if cfg.params:
#                 extra = json.loads(cfg.params) if isinstance(cfg.params, str) else cfg.params
#                 params.update(extra)

#             async with httpx.AsyncClient(timeout=20) as client:
#                 resp = await client.get("https://newsapi.org/v2/everything", params=params)
#             resp.raise_for_status()
#             articles = resp.json().get("articles", [])
#             return self.ok(pd.json_normalize(articles).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)