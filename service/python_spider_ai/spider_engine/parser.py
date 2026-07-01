"""
RuleParser with XPath/CSS/Regex triple extraction for:
- Novel info (title, author, cover, description)
- Catalog (chapter list with URLs)
- Chapter content parsing
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urljoin

from lxml import etree, html

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class NovelInfo:
    """Parsed novel metadata."""
    title: str = ""
    author: str = ""
    cover_url: str = ""
    description: str = ""
    category: str = ""
    status: str = ""  # ongoing / completed
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ChapterItem:
    """A single chapter entry in a catalog."""
    title: str
    url: str
    index: int = 0
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ChapterContent:
    """Parsed chapter content."""
    title: str = ""
    content: str = ""
    prev_url: str = ""
    next_url: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseRule:
    """A single extraction rule supporting XPath, CSS, and Regex."""
    field_name: str
    rule_type: str  # "xpath", "css", "regex"
    rule_value: str
    attribute: Optional[str] = None  # html attribute to extract (e.g. "href", "src")
    default: Any = ""
    post_process: Optional[str] = None  # "strip", "int", "join", "first"


# ---------------------------------------------------------------------------
# RuleParser
# ---------------------------------------------------------------------------

class RuleParser:
    """
    Flexible parser supporting XPath, CSS selectors, and Regex extraction.

    Rules are loaded from PostgreSQL spider_rule table and support:
    - XPath 1.0 expressions
    - CSS selectors (converted to XPath internally)
    - Regex patterns with capture groups
    - Attribute extraction
    - Post-processing functions
    """

    # CSS to XPath mapping for common selectors
    @staticmethod
    def _css_to_xpath(css_selector: str) -> str:
        """
        Convert a subset of CSS selectors to XPath.
        For full support, use cssselect library.
        """
        try:
            from cssselect import GenericTranslator
            translator = GenericTranslator()
            return translator.css_to_xpath(css_selector)
        except ImportError:
            # Fallback: basic CSS-to-XPath conversions
            return RuleParser._basic_css_to_xpath(css_selector)

    @staticmethod
    def _basic_css_to_xpath(css: str) -> str:
        """Basic CSS-to-XPath fallback converter."""
        xpath = css

        # Tag selection: 'div' -> '//div'
        if re.match(r'^[a-zA-Z][a-zA-Z0-9]*$', xpath):
            return f'//{xpath}'

        # ID: '#myid' -> '//*[@id="myid"]'
        xpath = re.sub(r'#([\w-]+)', r'*[@id="\1"]', xpath)
        xpath = re.sub(r'^//\*\[@id', '//*[@id', xpath)
        if xpath.startswith('*[@id'):
            xpath = '//' + xpath

        # Class: '.myclass' -> '//*[contains(@class,"myclass")]'
        xpath = re.sub(r'\.([\w-]+)', r'*[contains(@class,"\1")]', xpath)
        if xpath.startswith('*[contains'):
            xpath = '//' + xpath

        # Attribute: '[attr=value]'
        xpath = re.sub(r'\[(\w+)=["\']([^"\']*)["\']\]', r'[@\1="\2"]', xpath)

        # Descendant combinator: ' ' -> '//'
        # Child combinator: '>' -> '/'

        return xpath

    # XPath injection blacklist — reject dangerous XPath function calls
    _FORBIDDEN_XPATH_FUNCTIONS = [
        'document(',
        'unparsed-entity-uri(',
        'system-property(',
    ]

    @staticmethod
    def _validate_xpath(rule_value: str) -> None:
        """Raise ValueError if rule_value contains forbidden XPath functions."""
        lower = rule_value.lower()
        for forbidden in RuleParser._FORBIDDEN_XPATH_FUNCTIONS:
            if forbidden in lower:
                raise ValueError(
                    f"Forbidden XPath function detected: {forbidden}"
                )

    @staticmethod
    def _extract_by_xpath(
        tree: etree._Element,
        rule: ParseRule,
    ) -> Union[str, List[str]]:
        """Extract content using XPath."""
        # Validate against XPath injection
        RuleParser._validate_xpath(rule.rule_value)

        try:
            results = tree.xpath(rule.rule_value)
        except etree.XPathEvalError as e:
            logger.error("XPath error in rule '%s': %s", rule.field_name, e)
            return rule.default

        if not results:
            return rule.default

        extracted = []
        for r in results:
            if isinstance(r, etree._Element):
                if rule.attribute:
                    val = r.get(rule.attribute, '')
                else:
                    val = (r.text or '') + ''.join(
                        html.tostring(child, encoding='unicode')
                        for child in r.iterchildren()
                    )
                extracted.append(val)
            elif isinstance(r, str):
                extracted.append(r)
            else:
                extracted.append(str(r))

        result = RuleParser._apply_post_process(
            extracted, rule.post_process or ('first' if rule.attribute else 'join')
        )
        return result

    @staticmethod
    def _extract_by_css(
        tree: etree._Element,
        rule: ParseRule,
    ) -> Union[str, List[str]]:
        """Extract content using CSS selector (converted to XPath)."""
        xpath_expr = RuleParser._css_to_xpath(rule.rule_value)
        xpath_rule = ParseRule(
            field_name=rule.field_name,
            rule_type='xpath',
            rule_value=xpath_expr,
            attribute=rule.attribute,
            default=rule.default,
            post_process=rule.post_process,
        )
        return RuleParser._extract_by_xpath(tree, xpath_rule)

    @staticmethod
    def _extract_by_regex(
        text: str,
        rule: ParseRule,
    ) -> Union[str, List[str]]:
        """Extract content using Regex."""
        try:
            matches = re.findall(rule.rule_value, text, re.DOTALL | re.MULTILINE)
        except re.error as e:
            logger.error("Regex error in rule '%s': %s", rule.field_name, e)
            return rule.default

        if not matches:
            return rule.default

        # If matches are tuples (multiple groups), take first group
        if matches and isinstance(matches[0], tuple):
            matches = [m[0] if m else '' for m in matches]

        result = RuleParser._apply_post_process(
            list(matches), rule.post_process or 'first'
        )
        return result

    @staticmethod
    def _apply_post_process(
        values: List[str],
        post_process: str,
    ) -> Union[str, List[str]]:
        """Apply post-processing to extracted values."""
        # Filter empty
        values = [v.strip() for v in values if v and v.strip()]

        if not values:
            return "" if 'first' in post_process or 'join' in post_process else []

        if post_process == 'first':
            return values[0]
        elif post_process == 'join':
            return '\n'.join(values)
        elif post_process == 'int':
            try:
                return int(re.sub(r'[^\d]', '', values[0]))
            except (ValueError, IndexError):
                return 0
        elif post_process == 'strip':
            return [v.strip() for v in values]
        else:
            return values[0] if len(values) == 1 else values

    # ------------------------------------------------------------------
    # High-level parsing methods
    # ------------------------------------------------------------------

    def parse_html(self, html_content: str) -> etree._Element:
        """Parse HTML content into an lxml tree."""
        try:
            # Try direct parsing
            tree = html.fromstring(html_content)
            return tree
        except Exception:
            # Try to clean and re-parse
            cleaned = html_content.encode('utf-8', errors='replace').decode('utf-8', errors='replace')
            try:
                tree = html.fromstring(cleaned)
                return tree
            except Exception:
                # Use html5parser as fallback
                try:
                    from lxml.html import html5parser
                    tree = html5parser.document_fromstring(html_content)
                    return tree
                except ImportError:
                    raise ValueError("Unable to parse HTML content")

    def extract_value(
        self,
        tree_or_text: Union[etree._Element, str],
        rule: ParseRule,
    ) -> Union[str, List[str]]:
        """
        Extract a value using the specified rule.

        Args:
            tree_or_text: lxml Element tree or raw text (for regex).
            rule: The ParseRule to apply.

        Returns:
            Extracted value(s).
        """
        if rule.rule_type == 'xpath':
            if isinstance(tree_or_text, str):
                tree_or_text = self.parse_html(tree_or_text)
            return self._extract_by_xpath(tree_or_text, rule)
        elif rule.rule_type == 'css':
            if isinstance(tree_or_text, str):
                tree_or_text = self.parse_html(tree_or_text)
            return self._extract_by_css(tree_or_text, rule)
        elif rule.rule_type == 'regex':
            if not isinstance(tree_or_text, str):
                tree_or_text = html.tostring(tree_or_text, encoding='unicode')
            return self._extract_by_regex(tree_or_text, rule)
        else:
            logger.error("Unknown rule type: %s", rule.rule_type)
            return rule.default

    def extract_novel_info(
        self,
        html_content: str,
        rules: List[ParseRule],
        base_url: str = "",
    ) -> NovelInfo:
        """
        Extract novel metadata using the provided rules.

        Args:
            html_content: Raw HTML of the novel page.
            rules: List of ParseRules for each field.
            base_url: Base URL for resolving relative URLs.

        Returns:
            NovelInfo dataclass.
        """
        tree = self.parse_html(html_content)
        info = NovelInfo()

        field_map = {
            'title': 'title',
            'author': 'author',
            'cover': 'cover_url',
            'cover_url': 'cover_url',
            'description': 'description',
            'category': 'category',
            'status': 'status',
        }

        for rule in rules:
            value = self.extract_value(tree, rule)
            if isinstance(value, list):
                value = value[0] if value else ''

            # Resolve relative URLs for URL fields
            if rule.attribute in ('href', 'src') and base_url:
                value = urljoin(base_url, value)

            field_name = field_map.get(rule.field_name, rule.field_name)
            if hasattr(info, field_name):
                setattr(info, field_name, value)
            else:
                info.extra[rule.field_name] = value

        return info

    def parse_catalog(
        self,
        html_content: str,
        item_rule: ParseRule,
        title_rule: ParseRule,
        url_rule: ParseRule,
        base_url: str = "",
        index_rule: Optional[ParseRule] = None,
    ) -> List[ChapterItem]:
        """
        Parse chapter catalog from HTML.

        Args:
            html_content: Raw HTML of the catalog page.
            item_rule: Rule to select each chapter item container.
            title_rule: Rule to extract chapter title from each item.
            url_rule: Rule to extract chapter URL from each item.
            base_url: Base URL for resolving relative URLs.
            index_rule: Optional rule to extract chapter index.

        Returns:
            List of ChapterItem dataclasses.
        """
        tree = self.parse_html(html_content)
        chapters: List[ChapterItem] = []

        # Get all item elements
        item_elements = self.extract_value(tree, item_rule)
        if isinstance(item_elements, str):
            # Single result, try to find all matching items differently
            try:
                items = tree.xpath(item_rule.rule_value)
            except Exception:
                items = []
        else:
            items = []
            # Re-extract using XPath directly
            if item_rule.rule_type in ('xpath',):
                try:
                    items = tree.xpath(item_rule.rule_value)
                except Exception:
                    items = []
            elif item_rule.rule_type == 'css':
                xpath_expr = self._css_to_xpath(item_rule.rule_value)
                try:
                    items = tree.xpath(xpath_expr)
                except Exception:
                    items = []

        for idx, item in enumerate(items):
            title = self.extract_value(item, title_rule)
            url = self.extract_value(item, url_rule)

            if isinstance(title, list):
                title = title[0] if title else ''
            if isinstance(url, list):
                url = url[0] if url else ''

            title = str(title).strip()
            url = str(url).strip()

            if not title or not url:
                continue

            if base_url:
                url = urljoin(base_url, url)

            chapter_index = idx
            if index_rule:
                idx_val = self.extract_value(item, index_rule)
                if isinstance(idx_val, list):
                    idx_val = idx_val[0] if idx_val else 0
                try:
                    chapter_index = int(idx_val)
                except (ValueError, TypeError):
                    chapter_index = idx

            chapters.append(ChapterItem(title=title, url=url, index=chapter_index))

        logger.info("Parsed %d chapters from catalog", len(chapters))
        return chapters

    def parse_chapter_content(
        self,
        html_content: str,
        title_rule: Optional[ParseRule] = None,
        content_rule: Optional[ParseRule] = None,
        prev_rule: Optional[ParseRule] = None,
        next_rule: Optional[ParseRule] = None,
        base_url: str = "",
        encoding: Optional[str] = None,
    ) -> ChapterContent:
        """
        Parse chapter content from HTML.

        Args:
            html_content: Raw HTML of the chapter page.
            title_rule: Rule to extract chapter title.
            content_rule: Rule to extract chapter body text.
            prev_rule: Rule to extract previous chapter URL.
            next_rule: Rule to extract next chapter URL.
            base_url: Base URL for resolving relative URLs.
            encoding: Override content encoding.

        Returns:
            ChapterContent dataclass.
        """
        tree = self.parse_html(html_content)
        content = ChapterContent()

        if title_rule:
            val = self.extract_value(tree, title_rule)
            if isinstance(val, list):
                val = val[0] if val else ''
            content.title = str(val).strip()

        if content_rule:
            val = self.extract_value(tree, content_rule)
            if isinstance(val, list):
                val = '\n'.join(val)
            content.content = str(val)

        if prev_rule:
            val = self.extract_value(tree, prev_rule)
            if isinstance(val, list):
                val = val[0] if val else ''
            if val and base_url:
                val = urljoin(base_url, val)
            content.prev_url = str(val)

        if next_rule:
            val = self.extract_value(tree, next_rule)
            if isinstance(val, list):
                val = val[0] if val else ''
            if val and base_url:
                val = urljoin(base_url, val)
            content.next_url = str(val)

        return content

    @staticmethod
    def rules_from_db_rows(rows: List[Dict[str, Any]]) -> List[ParseRule]:
        """
        Convert database rows to ParseRule objects.

        Expected columns: field_name, rule_type, rule_value, attribute, default, post_process
        """
        rules = []
        for row in rows:
            rule = ParseRule(
                field_name=row.get('field_name', ''),
                rule_type=row.get('rule_type', 'xpath'),
                rule_value=row.get('rule_value', ''),
                attribute=row.get('element_attribute'),
                default=row.get('default_value', ''),
                post_process=row.get('post_process'),
            )
            rules.append(rule)
        return rules
