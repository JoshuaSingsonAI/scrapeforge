"""
config.py — Loads and validates selector config JSON files.
Provides a typed ScrapeConfig dataclass for use throughout the pipeline.

Field types supported:
  • Single field    — one selector → one CSV column
  • Multiple field  — one selector, all matches joined → one CSV column (e.g. all images)
  • Composite field — multiple selectors → one CSV column (e.g. title + subtitle merged)
"""

import json
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import List, Optional

import jsonschema

_SCHEMA_PATH = Path(__file__).parent / "selector_schema.json"


@dataclass
class FieldSelector:
    field: str
    # Either `selector` (single) or `selectors` (composite) must be provided.
    selector: str = ""                    # Single CSS selector
    selectors: List[str] = dc_field(default_factory=list)  # Composite: multiple selectors → 1 column
    attribute: str = "text"
    multiple: bool = False               # Grab ALL matches per selector and join
    separator: str = ";"                 # Separator for joining multiple values
    strip: bool = True
    regex: Optional[str] = None          # Optional regex pattern for extraction

    @property
    def is_composite(self) -> bool:
        """True when this field merges multiple selectors into one column."""
        return bool(self.selectors)

    @property
    def all_selectors(self) -> list[str]:
        """Unified list of selectors regardless of type."""
        return self.selectors if self.is_composite else ([self.selector] if self.selector else [])


@dataclass
class ListingConfig:
    item_link_selector: str
    item_link_attribute: str = "href"
    item_link_prefix: str = ""
    next_page_selector: Optional[str] = None
    next_page_attribute: str = "href"
    scroll_trigger: bool = False
    scroll_target_selector: Optional[str] = None
    scroll_max_pages: int = 500
    max_pages: int = 500


@dataclass
class ScrapeConfig:
    site_domain: str
    version: str
    listing: ListingConfig
    detail: list[FieldSelector]
    fetcher: str = "stealthy"
    listing_fetcher: str = "dynamic"
    concurrency: int = 5
    delay_min: float = 1.0
    delay_max: float = 3.0
    max_retries: int = 3

    @property
    def detail_fields(self) -> list[str]:
        return [f.field for f in self.detail]


def load_config(config_path: str | Path) -> ScrapeConfig:
    """
    Load a selector config JSON, validate against schema, and return a ScrapeConfig.
    Raises ValueError with a helpful message on validation failure.
    """
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    with open(_SCHEMA_PATH, "r", encoding="utf-8") as fh:
        schema = json.load(fh)

    try:
        jsonschema.validate(instance=raw, schema=schema)
    except jsonschema.ValidationError as e:
        raise ValueError(f"Invalid selector config at '{path}': {e.message}") from e

    # Build ListingConfig
    lst = raw["listing"]
    listing = ListingConfig(
        item_link_selector=lst["item_link_selector"],
        item_link_attribute=lst.get("item_link_attribute", "href"),
        item_link_prefix=lst.get("item_link_prefix", ""),
        next_page_selector=lst.get("next_page_selector"),
        next_page_attribute=lst.get("next_page_attribute", "href"),
        scroll_trigger=lst.get("scroll_trigger", False),
        scroll_target_selector=lst.get("scroll_target_selector"),
        scroll_max_pages=lst.get("scroll_max_pages", 500),
        max_pages=lst.get("max_pages", 500),
    )

    # Build FieldSelectors — supports both single selector and composite (selectors list)
    detail = []
    for d in raw["detail"]:
        sel_single = d.get("selector", "")
        sel_multi = d.get("selectors", [])
        if not sel_single and not sel_multi:
            raise ValueError(
                f"Field '{d.get('field', '?')}' must have either 'selector' or 'selectors'."
            )
        detail.append(FieldSelector(
            field=d["field"],
            selector=sel_single,
            selectors=sel_multi,
            attribute=d.get("attribute", "text"),
            multiple=d.get("multiple", False),
            separator=d.get("separator", ";"),
            strip=d.get("strip", True),
            regex=d.get("regex"),
        ))

    return ScrapeConfig(
        site_domain=raw["site_domain"],
        version=raw["version"],
        listing=listing,
        detail=detail,
        fetcher=raw.get("fetcher", "stealthy"),
        listing_fetcher=raw.get("listing_fetcher", "dynamic"),
        concurrency=raw.get("concurrency", 5),
        delay_min=raw.get("delay_min", 1.0),
        delay_max=raw.get("delay_max", 3.0),
        max_retries=raw.get("max_retries", 3),
    )


def config_summary(cfg: ScrapeConfig) -> dict:
    """Human-readable summary dict for display in the CLI."""
    composite_count = sum(1 for f in cfg.detail if f.is_composite)
    return {
        "Domain": cfg.site_domain,
        "Version": cfg.version,
        "Listing Fetcher": cfg.listing_fetcher,
        "Detail Fetcher": cfg.fetcher,
        "Scroll enabled": cfg.listing.scroll_trigger,
        "Pagination": "yes" if cfg.listing.next_page_selector else "no",
        "Detail fields": ", ".join(cfg.detail_fields),
        "Composite fields": str(composite_count) if composite_count else "none",
        "Concurrency": cfg.concurrency,
        "Delay (s)": f"{cfg.delay_min}–{cfg.delay_max}",
        "Max retries": cfg.max_retries,
    }
