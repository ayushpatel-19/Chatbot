# # connectors/file_connectors.py
# """
# File-based connectors:
# CSV, TSV, Excel, JSON, JSONL, XML, YAML, Parquet, Avro, ORC,
# PDF, Word (DOC/DOCX), PowerPoint (PPT/PPTX), TXT, Markdown
# """
# from __future__ import annotations

# import io
# import json
# import logging
# from pathlib import Path
# from typing import Dict, List

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)


# # ── Helpers ───────────────────────────────────────────────────────────────────

# def _bytes(cfg: ConnectorConfig) -> bytes:
#     if cfg.file_content:
#         return cfg.file_content
#     if cfg.file_path:
#         return Path(cfg.file_path).read_bytes()
#     raise ValueError("No file_content or file_path provided")

# def _text(cfg: ConnectorConfig, encoding="utf-8") -> str:
#     raw = _bytes(cfg)
#     for enc in (encoding, "latin-1", "cp1252"):
#         try:
#             return raw.decode(enc)
#         except UnicodeDecodeError:
#             continue
#     return raw.decode("utf-8", errors="replace")


# # ── CSV ───────────────────────────────────────────────────────────────────────

# class CSVConnector(BaseConnector):
#     source_type  = "csv"
#     display_name = "CSV File"
#     category     = "files"
#     description  = "Comma-separated values file"
#     icon         = "📄"
#     config_fields = [{"name": "file", "type": "file", "label": "CSV File", "accept": ".csv"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             raw = _bytes(cfg)
#             for enc in ("utf-8", "latin-1", "cp1252", "iso-8859-1"):
#                 try:
#                     df = pd.read_csv(io.BytesIO(raw), encoding=enc, low_memory=False)
#                     df = df.fillna("")
#                     return self.ok(df, cfg)
#                 except UnicodeDecodeError:
#                     continue
#             return self.err("Cannot decode CSV with any known encoding", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class TSVConnector(BaseConnector):
#     source_type  = "tsv"
#     display_name = "TSV File"
#     category     = "files"
#     description  = "Tab-separated values file"
#     icon         = "📄"
#     config_fields = [{"name": "file", "type": "file", "label": "TSV File", "accept": ".tsv"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             df = pd.read_csv(io.BytesIO(_bytes(cfg)), sep="\t", low_memory=False)
#             return self.ok(df.fillna(""), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Excel ─────────────────────────────────────────────────────────────────────

# class ExcelConnector(BaseConnector):
#     source_type  = "xlsx"
#     display_name = "Excel Spreadsheet"
#     category     = "files"
#     description  = "Excel .xlsx / .xls / .xlsm files (all sheets merged)"
#     icon         = "📊"
#     config_fields = [{"name": "file", "type": "file", "label": "Excel File", "accept": ".xlsx,.xls,.xlsm"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             raw  = _bytes(cfg)
#             xlsx = pd.ExcelFile(io.BytesIO(raw), engine="openpyxl")
#             all_data: List[Dict] = []
#             for sheet in xlsx.sheet_names:
#                 try:
#                     df = pd.read_excel(io.BytesIO(raw), sheet_name=sheet, engine="openpyxl")
#                     df = df.fillna("")
#                     if len(xlsx.sheet_names) > 1:
#                         df["_sheet"] = sheet
#                     all_data.extend(df.to_dict("records"))
#                 except Exception as se:
#                     logger.warning(f"Sheet '{sheet}' skipped: {se}")
#             if not all_data:
#                 return self.err("No data found in Excel file", cfg)
#             return self.ok(pd.DataFrame(all_data), cfg, sheets=xlsx.sheet_names)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # register .xls alias
# class XLSConnector(ExcelConnector):
#     source_type  = "xls"
#     display_name = "Excel (Legacy)"
#     description  = "Legacy .xls Excel files"
#     icon         = "📊"


# class XLSMConnector(ExcelConnector):
#     source_type  = "xlsm"
#     display_name = "Excel Macro-Enabled"
#     description  = ".xlsm macro-enabled Excel files"
#     icon         = "📊"


# # ── JSON / JSONL ──────────────────────────────────────────────────────────────

# class JSONConnector(BaseConnector):
#     source_type  = "json"
#     display_name = "JSON File"
#     category     = "files"
#     description  = "JSON file — arrays, objects, or nested structures"
#     icon         = "🗂️"
#     config_fields = [{"name": "file", "type": "file", "label": "JSON File", "accept": ".json"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             data = json.loads(_text(cfg))
#             df = self.safe_df(data)
#             if df.empty:
#                 return self.err("JSON produced no rows", cfg)
#             return self.ok(df.fillna(""), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class JSONLConnector(BaseConnector):
#     source_type  = "jsonl"
#     display_name = "JSON Lines"
#     category     = "files"
#     description  = "JSONL / NDJSON — one JSON object per line"
#     icon         = "🗂️"
#     config_fields = [{"name": "file", "type": "file", "label": "JSONL File", "accept": ".jsonl,.ndjson"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             records = [json.loads(l) for l in _text(cfg).splitlines() if l.strip()]
#             if not records:
#                 return self.err("No records found in JSONL", cfg)
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── XML ───────────────────────────────────────────────────────────────────────

# class XMLConnector(BaseConnector):
#     source_type   = "xml"
#     display_name  = "XML File"
#     category      = "files"
#     description   = "XML data file — streaming parser, handles large exports"
#     icon          = "🗂️"
#     config_fields = [{"name": "file", "type": "file", "label": "XML File", "accept": ".xml"}]

#     # Hard caps to prevent 10-15 minute ingestions on large XML exports
#     MAX_ROWS = 50_000
#     MAX_COLS = 100

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             # FIX: _bytes() (file read) AND _parse_xml() are both blocking sync ops.
#             # Path.read_bytes() on a large XML file freezes the event loop for seconds.
#             # Move BOTH inside run_in_executor so the event loop stays free.
#             import asyncio

#             def _read_and_parse():
#                 raw = _bytes(cfg)
#                 return self._parse_xml(raw)

#             loop = asyncio.get_running_loop()
#             df, truncated = await loop.run_in_executor(None, _read_and_parse)

#             if df is None or df.empty:
#                 return self.err("No tabular records found in XML", cfg)

#             if len(df.columns) > self.MAX_COLS:
#                 logger.warning(f"XML: {len(df.columns)} cols → capping to {self.MAX_COLS}")
#                 df = df.iloc[:, :self.MAX_COLS]

#             df = df.fillna("")
#             extra = {}
#             if truncated:
#                 extra["warning"] = (
#                     f"XML had >{self.MAX_ROWS:,} records; loaded first {self.MAX_ROWS:,} rows."
#                 )
#                 logger.warning(extra["warning"])

#             return self.ok(df, cfg, **extra)
#         except Exception as e:
#             logger.error(f"XMLConnector error: {e}")
#             return self.err(str(e), cfg)

#     def _parse_xml(self, raw: bytes):
#         """
#         Returns (DataFrame | None, truncated: bool).

#         Strategy 1 — pd.read_xml() flat: instant for simple/flat XML.
#         Strategy 2 — pd.read_xml() with explicit XPath: handles nested structures.
#         Strategy 3 — iterparse() streaming SAX: for large/complex XML.

#         FIXES applied:
#         - Strategy 1 result is REJECTED if all-NaN (pd.read_xml parsed the structure
#           but couldn't extract values — common with nested wrapper elements).
#         - Strategy 2 probes the detected record tag explicitly via XPath.
#         - Strategy 3 uses the CORRECT root.clear() memory pattern instead of
#           elem.clear() — clearing the processed element corrupted parent references
#           in Python's ElementTree, causing subsequent sibling elements to appear empty.
#         - _detect_record_tag now counts only DIRECT CHILDREN of root (depth=2),
#           not all nested tags, so it correctly identifies the record element even
#           when field names are as common as the record name.
#         """
#         import xml.etree.ElementTree as ET

#         # Strategy 1: pd.read_xml — fast C-level path for flat/simple XML
#         try:
#             df = pd.read_xml(io.BytesIO(raw))
#             # REJECT if result is all-NaN: pd.read_xml parsed structure but
#             # couldn't reach nested values (e.g. <Record><Data><ID>…)
#             if len(df) > 0 and not df.isnull().all().all():
#                 truncated = len(df) > self.MAX_ROWS
#                 if truncated:
#                     df = df.iloc[:self.MAX_ROWS]
#                 logger.info(f"XML via pd.read_xml: {len(df)} rows × {len(df.columns)} cols")
#                 return df, truncated
#         except Exception:
#             pass

#         # Detect the record-level tag (direct children of root only)
#         record_tag = self._detect_record_tag(raw, ET)
#         logger.info(f"XML detected record tag: '{record_tag}'")

#         # Strategy 2: pd.read_xml with explicit XPath — handles one level of nesting
#         if record_tag:
#             try:
#                 df = pd.read_xml(io.BytesIO(raw), xpath=f".//{record_tag}")
#                 if len(df) > 0 and not df.isnull().all().all():
#                     truncated = len(df) > self.MAX_ROWS
#                     if truncated:
#                         df = df.iloc[:self.MAX_ROWS]
#                     logger.info(f"XML via pd.read_xml xpath=//{record_tag}: {len(df)} rows × {len(df.columns)} cols")
#                     return df, truncated
#             except Exception:
#                 pass

#         # Strategy 3: iterparse streaming — handles any structure
#         logger.info("XML: using iterparse streaming")
#         truncated = False
#         records   = []

#         try:
#             context = ET.iterparse(io.BytesIO(raw), events=("start", "end"))
#             context = iter(context)
#             _event, root = next(context)  # grab root to call root.clear() later

#             for event, elem in context:
#                 if event != "end":
#                     continue
#                 tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag

#                 if record_tag is None or tag == record_tag:
#                     rec = self._elem_to_flat(elem, max_depth=5)
#                     if rec:
#                         records.append(rec)
#                     # CORRECT pattern: clear ROOT (not elem) to free already-
#                     # processed children from memory. Clearing elem directly
#                     # corrupts parent references for subsequent siblings.
#                     root.clear()

#                     if len(records) >= self.MAX_ROWS:
#                         truncated = True
#                         break

#         except ET.ParseError as e:
#             logger.error(f"XML ParseError: {e}")
#             if not records:
#                 return None, False

#         if not records:
#             return None, False

#         df = pd.DataFrame(records)
#         logger.info(f"XML via iterparse: {len(df)} rows × {len(df.columns)} cols"
#                     + (" [TRUNCATED]" if truncated else ""))
#         return df, truncated

#     def _detect_record_tag(self, raw: bytes, ET, scan: int = 500):
#         """
#         Find the most-repeated DIRECT CHILD tag of root — that's the record element.

#         FIXES:
#         - Tracks depth to count ONLY depth-2 elements (direct children of root).
#           Previously counted ALL nested tags, so a field like <Name> appearing
#           once per record was counted the same as <Record>, making the result
#           non-deterministic on ties.
#         - Removed elem.clear() during 'start' events. Clearing elements mid-parse
#           during start events corrupts ElementTree's internal parent-child links,
#           causing subsequent elements in the same subtree to appear empty.
#         """
#         depth  = 0
#         counts = {}
#         try:
#             for event, elem in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
#                 tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
#                 if event == "start":
#                     depth += 1
#                     if depth == 2:          # direct child of root only
#                         counts[tag] = counts.get(tag, 0) + 1
#                 else:
#                     depth -= 1
#                 if sum(counts.values()) >= scan:
#                     break
#         except Exception:
#             pass

#         if not counts:
#             return None
#         best = max(counts, key=lambda t: counts[t])
#         return best if counts[best] > 1 else None

#     def _elem_to_flat(self, elem, prefix="", max_depth=5):
#         """
#         Flatten an XML element to a dict without recursion explosion.

#         FIX: Leaf nodes now use the tag name as column name (not a generic
#         'text' suffix). e.g. <ID>1</ID> becomes {"ID": "1"} not {"ID_text": "1"}.
#         """
#         result = {}

#         # Attributes
#         for k, v in elem.attrib.items():
#             result[(prefix + k).lstrip("_")] = v

#         text     = (elem.text or "").strip()
#         children = list(elem)

#         if not children:
#             # Leaf node: use the tag name (stripped prefix) as the column key
#             if text:
#                 col = prefix.rstrip("_") or "value"
#                 result[col] = text
#             return result

#         if text:
#             result[(prefix + "text").lstrip("_") or "value"] = text

#         if max_depth <= 0:
#             all_text = " ".join(
#                 (c.text or "").strip() for c in elem.iter() if c.text and c.text.strip()
#             )
#             if all_text:
#                 result[(prefix + "content").lstrip("_") or "content"] = all_text
#             return result

#         # Group children by tag
#         groups = {}
#         for child in children:
#             tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
#             groups.setdefault(tag, []).append(child)

#         for tag, elems in groups.items():
#             if len(elems) == 1:
#                 child_dict = self._elem_to_flat(elems[0], f"{tag}_", max_depth - 1)
#                 # Hoist single-value dicts to use the tag name directly
#                 if len(child_dict) == 1:
#                     result[tag] = list(child_dict.values())[0]
#                 else:
#                     result.update(child_dict)
#             else:
#                 # Repeated children: index them to avoid column collision
#                 for i, child_elem in enumerate(elems[:10]):
#                     result.update(
#                         self._elem_to_flat(child_elem, f"{tag}_{i}_", max_depth - 1)
#                     )
#                 if len(elems) > 10:
#                     result[f"{tag}_count"] = len(elems)

#         return result


# # ── YAML ──────────────────────────────────────────────────────────────────────

# class YAMLConnector(BaseConnector):
#     source_type  = "yaml"
#     display_name = "YAML File"
#     category     = "files"
#     description  = "YAML configuration / data file"
#     icon         = "🗂️"
#     config_fields = [{"name": "file", "type": "file", "label": "YAML File", "accept": ".yaml,.yml"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import yaml  # pyyaml
#             data = yaml.safe_load(_text(cfg))
#             df = self.safe_df(data)
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("pyyaml not installed. Run: pip install pyyaml", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class YMLConnector(YAMLConnector):
#     source_type  = "yml"
#     display_name = "YAML File (.yml)"


# # ── Parquet / Avro / ORC ──────────────────────────────────────────────────────

# class ParquetConnector(BaseConnector):
#     source_type  = "parquet"
#     display_name = "Parquet File"
#     category     = "files"
#     description  = "Apache Parquet columnar storage"
#     icon         = "🗄️"
#     config_fields = [{"name": "file", "type": "file", "label": "Parquet File", "accept": ".parquet"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             df = pd.read_parquet(io.BytesIO(_bytes(cfg)))
#             return self.ok(df.fillna(""), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class AvroConnector(BaseConnector):
#     source_type  = "avro"
#     display_name = "Avro File"
#     category     = "files"
#     description  = "Apache Avro binary data file"
#     icon         = "🗄️"
#     config_fields = [{"name": "file", "type": "file", "label": "Avro File", "accept": ".avro"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import fastavro
#             raw = _bytes(cfg)
#             reader = fastavro.reader(io.BytesIO(raw))
#             records = list(reader)
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("fastavro not installed. Run: pip install fastavro", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class ORCConnector(BaseConnector):
#     source_type  = "orc"
#     display_name = "ORC File"
#     category     = "files"
#     description  = "Apache ORC columnar storage"
#     icon         = "🗄️"
#     config_fields = [{"name": "file", "type": "file", "label": "ORC File", "accept": ".orc"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import pyarrow.orc as orc
#             table = orc.read_table(io.BytesIO(_bytes(cfg)))
#             return self.ok(table.to_pandas().fillna(""), cfg)
#         except ImportError:
#             return self.err("pyarrow not installed. Run: pip install pyarrow", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── PDF ───────────────────────────────────────────────────────────────────────

# class PDFConnector(BaseConnector):
#     source_type  = "pdf"
#     display_name = "PDF Document"
#     category     = "files"
#     description  = "PDF — extracts text and tables"
#     icon         = "📕"
#     config_fields = [{"name": "file", "type": "file", "label": "PDF File", "accept": ".pdf"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import fitz
#             doc    = fitz.open(stream=_bytes(cfg), filetype="pdf")
#             pages  = []
#             for i in range(len(doc)):
#                 text = doc[i].get_text().strip()
#                 if text:
#                     pages.append({"page_number": i + 1, "content": text,
#                                   "word_count": len(text.split())})
#             if not pages:
#                 return self.err("No extractable text in PDF", cfg)
#             return self.ok(pd.DataFrame(pages), cfg, total_pages=len(doc))
#         except ImportError:
#             return self.err("PyMuPDF not installed. Run: pip install pymupdf", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Word (DOC / DOCX) ─────────────────────────────────────────────────────────

# class DOCXConnector(BaseConnector):
#     source_type  = "docx"
#     display_name = "Word Document"
#     category     = "files"
#     description  = "Microsoft Word .docx / .doc files"
#     icon         = "📝"
#     config_fields = [{"name": "file", "type": "file", "label": "Word File", "accept": ".docx,.doc"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from docx import Document
#             doc     = Document(io.BytesIO(_bytes(cfg)))
#             records = []

#             for i, para in enumerate(doc.paragraphs):
#                 if para.text.strip():
#                     records.append({
#                         "type":    "paragraph",
#                         "index":   i + 1,
#                         "style":   para.style.name,
#                         "content": para.text.strip(),
#                     })

#             for ti, table in enumerate(doc.tables):
#                 headers = [c.text.strip() for c in table.rows[0].cells] if table.rows else []
#                 for ri, row in enumerate(table.rows[1:], 1):
#                     rd = {"type": "table_row", "table": ti, "row": ri}
#                     for hi, cell in enumerate(row.cells):
#                         key = headers[hi] if hi < len(headers) else f"col_{hi}"
#                         rd[key] = cell.text.strip()
#                     records.append(rd)

#             if not records:
#                 return self.err("No content found in Word document", cfg)
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("python-docx not installed. Run: pip install python-docx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class DOCConnector(DOCXConnector):
#     source_type  = "doc"
#     display_name = "Word Document (Legacy)"
#     description  = "Legacy .doc Word files"


# # ── PowerPoint (PPT / PPTX) ───────────────────────────────────────────────────

# class PPTXConnector(BaseConnector):
#     source_type  = "pptx"
#     display_name = "PowerPoint Presentation"
#     category     = "files"
#     description  = "Microsoft PowerPoint .pptx / .ppt files"
#     icon         = "📊"
#     config_fields = [{"name": "file", "type": "file", "label": "PowerPoint File", "accept": ".pptx,.ppt"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from pptx import Presentation
#             prs     = Presentation(io.BytesIO(_bytes(cfg)))
#             records = []

#             for si, slide in enumerate(prs.slides):
#                 texts = []
#                 for shape in slide.shapes:
#                     if shape.has_text_frame:
#                         for para in shape.text_frame.paragraphs:
#                             t = para.text.strip()
#                             if t:
#                                 texts.append(t)
#                 if texts:
#                     records.append({
#                         "slide_number": si + 1,
#                         "content":      "\n".join(texts),
#                         "word_count":   sum(len(t.split()) for t in texts),
#                     })

#             if not records:
#                 return self.err("No text found in PowerPoint", cfg)
#             return self.ok(pd.DataFrame(records), cfg, total_slides=len(prs.slides))
#         except ImportError:
#             return self.err("python-pptx not installed. Run: pip install python-pptx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class PPTConnector(PPTXConnector):
#     source_type  = "ppt"
#     display_name = "PowerPoint (Legacy)"
#     description  = "Legacy .ppt PowerPoint files"


# # ── TXT / Markdown ────────────────────────────────────────────────────────────

# class TXTConnector(BaseConnector):
#     source_type  = "txt"
#     display_name = "Text File"
#     category     = "files"
#     description  = "Plain text file — chunked for ingestion"
#     icon         = "📄"
#     config_fields = [{"name": "file", "type": "file", "label": "Text File", "accept": ".txt"}]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             content    = _text(cfg)
#             chunk_size = cfg.extra.get("chunk_size", 500)
#             chunks = [
#                 {"chunk": i // chunk_size + 1,
#                  "content": content[i:i + chunk_size].strip(),
#                  "word_count": len(content[i:i + chunk_size].split())}
#                 for i in range(0, len(content), chunk_size)
#                 if content[i:i + chunk_size].strip()
#             ]
#             return self.ok(pd.DataFrame(chunks), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class MarkdownConnector(TXTConnector):
#     source_type  = "md"
#     display_name = "Markdown File"
#     description  = "Markdown document — chunked by section"
#     icon         = "📝"

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             content  = _text(cfg)
#             sections = [s.strip() for s in content.split("\n\n") if s.strip()]
#             records  = [{"section": i + 1, "content": sec,
#                          "word_count": len(sec.split())}
#                         for i, sec in enumerate(sections)]
#             return self.ok(pd.DataFrame(records), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class MDXConnector(MarkdownConnector):
#     source_type  = "mdx"
#     display_name = "MDX File"
#     description  = "MDX (Markdown + JSX) document"
