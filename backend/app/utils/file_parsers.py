# file_parsers.py
import pandas as pd
import PyMuPDF  # fitz
from docx import Document
import json
import csv
from pathlib import Path
from typing import Dict, List, Any

class FileParser:
    """Universal file parser - handles multiple formats"""

    @staticmethod
    def parse_file(file_path: str) -> Dict[str, Any]:
        """
        Auto-detect and parse any supported file format

        Args:
            file_path: Path to file

        Returns:
            Dict with parsed data and metadata
        """
        file_ext = Path(file_path).suffix.lower()

        parsers = {
            '.csv': FileParser.parse_csv,
            '.tsv': FileParser.parse_tsv,
            '.xlsx': FileParser.parse_excel,
            '.xls': FileParser.parse_excel,
            '.json': FileParser.parse_json,
            '.jsonl': FileParser.parse_jsonl,
            '.pdf': FileParser.parse_pdf,
            '.docx': FileParser.parse_docx,
            '.txt': FileParser.parse_text,
            '.md': FileParser.parse_text,
        }

        parser = parsers.get(file_ext)

        if not parser:
            return {
                "success": False,
                "error": f"Unsupported file type: {file_ext}",
                "data": []
            }

        try:
            result = parser(file_path)
            result['success'] = True
            result['file_type'] = file_ext[1:]  # Remove dot
            result['file_name'] = Path(file_path).name
            return result
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "file_type": file_ext[1:],
                "data": []
            }

    @staticmethod
    def parse_csv(file_path: str) -> Dict:
        """Parse CSV file"""
        # Try different encodings
        encodings = ['utf-8', 'latin-1', 'iso-8859-1', 'cp1252']

        for encoding in encodings:
            try:
                df = pd.read_csv(file_path, encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            # If all encodings fail, use errors='ignore'
            df = pd.read_csv(file_path, encoding='utf-8', errors='ignore')

        # Handle missing values
        df = df.fillna('')

        return {
            "data": df.to_dict('records'),
            "columns": list(df.columns),
            "row_count": len(df),
            "dtypes": {col: str(dtype) for col, dtype in df.dtypes.items()},
            "sample": df.head(3).to_dict('records')
        }

    @staticmethod
    def parse_tsv(file_path: str) -> Dict:
        """Parse TSV (Tab-Separated Values) file"""
        df = pd.read_csv(file_path, sep='\t', encoding='utf-8')
        df = df.fillna('')

        return {
            "data": df.to_dict('records'),
            "columns": list(df.columns),
            "row_count": len(df),
            "dtypes": {col: str(dtype) for col, dtype in df.dtypes.items()},
            "sample": df.head(3).to_dict('records')
        }

    @staticmethod
    def parse_excel(file_path: str) -> Dict:
        """Parse Excel file (both .xlsx and .xls)"""
        # Read all sheets
        excel_file = pd.ExcelFile(file_path)

        all_data = []
        sheet_info = {}

        for sheet_name in excel_file.sheet_names:
            df = pd.read_excel(file_path, sheet_name=sheet_name)
            df = df.fillna('')

            sheet_data = df.to_dict('records')
            all_data.extend(sheet_data)

            sheet_info[sheet_name] = {
                "row_count": len(df),
                "columns": list(df.columns)
            }

        # Use first sheet for primary data
        first_sheet = pd.read_excel(file_path, sheet_name=0)

        return {
            "data": all_data,
            "columns": list(first_sheet.columns),
            "row_count": len(all_data),
            "sheets": sheet_info,
            "dtypes": {col: str(dtype) for col, dtype in first_sheet.dtypes.items()},
            "sample": first_sheet.head(3).to_dict('records')
        }

    @staticmethod
    def parse_json(file_path: str) -> Dict:
        """Parse JSON file"""
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        # Handle different JSON structures
        if isinstance(data, list):
            records = data
        elif isinstance(data, dict):
            # Check if it's a dict of arrays (common format)
            if all(isinstance(v, list) for v in data.values()):
                # Convert columnar format to row format
                df = pd.DataFrame(data)
                records = df.to_dict('records')
            else:
                records = [data]
        else:
            records = [{"value": data}]

        columns = list(records[0].keys()) if records else []

        return {
            "data": records,
            "columns": columns,
            "row_count": len(records),
            "sample": records[:3] if len(records) > 0 else []
        }

    @staticmethod
    def parse_jsonl(file_path: str) -> Dict:
        """Parse JSONL (JSON Lines) file"""
        records = []

        with open(file_path, 'r', encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    records.append(json.loads(line))

        columns = list(records[0].keys()) if records else []

        return {
            "data": records,
            "columns": columns,
            "row_count": len(records),
            "sample": records[:3]
        }

    @staticmethod
    def parse_pdf(file_path: str) -> Dict:
        """Parse PDF file - extract text"""
        doc = PyMuPDF.open(file_path)

        pages = []
        all_text = []

        for page_num in range(len(doc)):
            page = doc[page_num]
            text = page.get_text()

            pages.append({
                "page_number": page_num + 1,
                "content": text,
                "word_count": len(text.split())
            })

            all_text.append(text)

        doc.close()

        # Try to extract tables (if any)
        tables = FileParser._extract_tables_from_pdf(file_path)

        return {
            "data": pages,
            "columns": ["page_number", "content", "word_count"],
            "row_count": len(pages),
            "total_pages": len(pages),
            "full_text": "\n\n".join(all_text),
            "tables": tables,
            "sample": pages[:3]
        }

    @staticmethod
    def _extract_tables_from_pdf(file_path: str) -> List[Dict]:
        """Attempt to extract tables from PDF"""
        try:
            import tabula
            tables = tabula.read_pdf(file_path, pages='all', multiple_tables=True)

            return [
                {
                    "table_index": idx,
                    "data": table.to_dict('records'),
                    "columns": list(table.columns)
                }
                for idx, table in enumerate(tables)
            ]
        except Exception:
            return []

    @staticmethod
    def parse_docx(file_path: str) -> Dict:
        """Parse Word document"""
        doc = Document(file_path)

        paragraphs = []
        tables_data = []

        # Extract paragraphs
        for idx, para in enumerate(doc.paragraphs):
            if para.text.strip():
                paragraphs.append({
                    "paragraph_number": idx + 1,
                    "content": para.text,
                    "style": para.style.name
                })

        # Extract tables
        for table_idx, table in enumerate(doc.tables):
            table_data = []
            for row in table.rows:
                row_data = [cell.text for cell in row.cells]
                table_data.append(row_data)

            if table_data:
                # First row as headers
                headers = table_data[0]
                rows = table_data[1:]

                tables_data.append({
                    "table_index": table_idx,
                    "data": [dict(zip(headers, row)) for row in rows],
                    "columns": headers
                })

        full_text = "\n".join([p["content"] for p in paragraphs])

        return {
            "data": paragraphs,
            "columns": ["paragraph_number", "content", "style"],
            "row_count": len(paragraphs),
            "full_text": full_text,
            "tables": tables_data,
            "sample": paragraphs[:3]
        }

    @staticmethod
    def parse_text(file_path: str) -> Dict:
        """Parse plain text or markdown file"""
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Split into chunks (paragraphs or fixed size)
        if '\n\n' in content:
            chunks = [chunk.strip() for chunk in content.split('\n\n') if chunk.strip()]
        else:
            # Fixed-size chunks
            chunk_size = 1000
            chunks = [
                content[i:i+chunk_size]
                for i in range(0, len(content), chunk_size)
            ]

        records = [
            {
                "chunk_number": idx + 1,
                "content": chunk,
                "word_count": len(chunk.split())
            }
            for idx, chunk in enumerate(chunks)
        ]

        return {
            "data": records,
            "columns": ["chunk_number", "content", "word_count"],
            "row_count": len(records),
            "full_text": content,
            "sample": records[:3]
        }

    @staticmethod
    def convert_to_dataframe(parsed_data: Dict) -> pd.DataFrame:
        """Convert parsed data to pandas DataFrame"""
        if not parsed_data.get('success', True):
            return pd.DataFrame()

        data = parsed_data.get('data', [])
        return pd.DataFrame(data)

    @staticmethod
    def detect_delimiter(file_path: str) -> str:
        """Auto-detect CSV delimiter"""
        with open(file_path, 'r', encoding='utf-8') as f:
            sample = f.read(4096)

        sniffer = csv.Sniffer()
        try:
            delimiter = sniffer.sniff(sample).delimiter
            return delimiter
        except Exception:
            return ','

# Global instance
file_parser = FileParser()
