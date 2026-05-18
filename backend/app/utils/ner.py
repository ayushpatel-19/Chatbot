from app.services.llm_service import llm_service
from typing import Dict, List
import json
import re

class NERService:
    """Named Entity Recognition using LLM - NO rule-based extraction"""

    async def extract_entities(self, text: str) -> Dict[str, List[str]]:
        """
        Extract named entities from text using LLM

        Args:
            text: Input text

        Returns:
            Dict of entity types and their values
        """
        prompt = f"""
Extract all named entities from this text:

Text: "{text}"

Identify and extract:
1. PERSON - Names of people
2. ORGANIZATION - Company names, organizations
3. LOCATION - Cities, states, countries, addresses
4. DATE - Dates, date ranges, time references
5. IDENTIFIER - IDs, codes, reference numbers
6. MONEY - Monetary amounts
7. PRODUCT - Product names
8. EMAIL - Email addresses
9. PHONE - Phone numbers
10. OTHER - Any other important entities

Return JSON:
{{
  "person": ["list of person names"],
  "organization": ["list of organizations"],
  "location": ["list of locations"],
  "date": ["list of dates"],
  "identifier": ["list of IDs/codes"],
  "money": ["list of monetary values"],
  "product": ["list of products"],
  "email": ["list of emails"],
  "phone": ["list of phone numbers"],
  "other": ["other entities"]
}}

Return ONLY valid JSON. If a category has no entities, use empty list [].
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = self.clean_json(response)
            entities = json.loads(cleaned)
            return entities
        except Exception as e:
            print(f"NER extraction error: {e}")
            # Fallback to regex-based extraction (minimal)
            return self._fallback_extraction(text)

    async def extract_search_entities(self, query: str) -> Dict:
        """
        Extract entities specifically for search queries

        Args:
            query: Search query

        Returns:
            Dict with extracted search criteria
        """
        prompt = f"""
User is searching for data with this query: "{query}"

Extract search entities:
1. What names/identifiers are they looking for?
2. What filters or criteria do they mention?
3. What time period (if any)?
4. What location (if any)?

Return JSON:
{{
  "search_terms": ["main search terms"],
  "names": ["person or entity names"],
  "identifiers": ["IDs, codes"],
  "filters": [
    {{
      "field_type": "semantic type (e.g., 'price', 'date', 'status')",
      "value": "value to filter",
      "operator": "equals|contains|greater|less"
    }}
  ],
  "time_period": "time reference if any",
  "location": "location if any"
}}

Return ONLY valid JSON.
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = self.clean_json(response)
            search_entities = json.loads(cleaned)
            return search_entities
        except:
            return {
                "search_terms": [query],
                "names": [],
                "identifiers": [],
                "filters": [],
                "time_period": None,
                "location": None
            }

    async def identify_entity_type(self, entity: str) -> str:
        """
        Determine what type of entity a string is

        Args:
            entity: Entity string

        Returns:
            Entity type
        """
        prompt = f"""
What type of entity is this: "{entity}"

Types: person, organization, location, date, identifier, product, email, phone, money, other

Return ONLY the type name, nothing else.
"""

        response = await llm_service.generate(prompt)
        return response.strip().lower()

    async def normalize_entity(self, entity: str, entity_type: str) -> str:
        """
        Normalize entity to standard format

        Args:
            entity: Entity value
            entity_type: Type of entity

        Returns:
            Normalized entity
        """
        prompt = f"""
Normalize this {entity_type}: "{entity}"

Return the standardized/canonical form.
For example:
- "john doe" -> "John Doe"
- "2024-01-15" or "Jan 15, 2024" -> "2024-01-15"
- "New York, NY" -> "New York, NY"

Return ONLY the normalized value.
"""

        response = await llm_service.generate(prompt)
        return response.strip()

    async def extract_relationships(self, text: str) -> List[Dict]:
        """
        Extract relationships between entities

        Args:
            text: Input text

        Returns:
            List of relationships
        """
        prompt = f"""
Extract relationships between entities in this text:

Text: "{text}"

Identify relationships like:
- Person works for Organization
- Product belongs to Company
- Transaction involves Customer and Product
- Location contains Organization

Return JSON array:
[
  {{
    "entity1": "first entity",
    "entity1_type": "type",
    "relationship": "relationship description",
    "entity2": "second entity",
    "entity2_type": "type"
  }}
]

Return ONLY valid JSON array.
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = self.clean_json(response)
            relationships = json.loads(cleaned)
            return relationships
        except:
            return []

    async def extract_key_phrases(self, text: str, max_phrases: int = 10) -> List[str]:
        """
        Extract key phrases from text

        Args:
            text: Input text
            max_phrases: Maximum number of phrases

        Returns:
            List of key phrases
        """
        prompt = f"""
Extract the {max_phrases} most important key phrases from this text:

Text: "{text}"

Return phrases that capture the main concepts and topics.
Return as JSON array: ["phrase1", "phrase2", ...]

Return ONLY valid JSON array.
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = self.clean_json(response)
            phrases = json.loads(cleaned)
            return phrases
        except:
            # Fallback: simple word frequency
            words = text.lower().split()
            return list(set(words))[:max_phrases]

    def _fallback_extraction(self, text: str) -> Dict[str, List[str]]:
        """
        Minimal fallback extraction using regex
        Only used if LLM fails
        """
        entities = {
            "person": [],
            "organization": [],
            "location": [],
            "date": [],
            "identifier": [],
            "money": [],
            "product": [],
            "email": [],
            "phone": [],
            "other": []
        }

        # Email
        email_pattern = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        entities["email"] = re.findall(email_pattern, text)

        # Phone (simple US format)
        phone_pattern = r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b'
        entities["phone"] = re.findall(phone_pattern, text)

        # Money
        money_pattern = r'\$\s*\d+(?:,\d{3})*(?:\.\d{2})?'
        entities["money"] = re.findall(money_pattern, text)

        # Date (basic patterns)
        date_pattern = r'\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b'
        entities["date"] = re.findall(date_pattern, text)

        return entities

    def clean_json(self, response: str) -> str:
        """Clean JSON from LLM response"""
        cleaned = response.strip()
        if cleaned.startswith('```json'):
            cleaned = cleaned[7:]
        if cleaned.startswith('```'):
            cleaned = cleaned[3:]
        if cleaned.endswith('```'):
            cleaned = cleaned[:-3]
        return cleaned.strip()

# Global instance
ner_service = NERService()
