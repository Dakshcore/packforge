"""Shared domain types (packages/shared/src/types.ts). Units: millimetres, grams, millilitres, INR.

The TS file declares `interface Brief` twice. TypeScript merges the two (and the
`BriefCommercial` fields it extends) into one type; here that is the single
`Brief` model below.
"""

from typing import Annotated, Literal

from pydantic import Field, StrictFloat, StrictInt

from app.schema import ApiModel

# A JavaScript number: int or float, but never a bool (Python counts True as 1;
# zod's z.number() refuses booleans). Ints stay ints, so 90 is not turned into 90.0.
JsNumber = Annotated[StrictInt | StrictFloat, Field()]

PRODUCT_CATEGORIES = ("food", "beverage", "cosmetic", "supplement", "electronics", "apparel", "other")
ProductCategory = Literal["food", "beverage", "cosmetic", "supplement", "electronics", "apparel", "other"]

DIELINE_FAMILIES = (
    "tuck-end", "mailer", "shipper", "tray", "auto-bottom", "two-piece", "sleeve", "pouch", "label", "rigid",
)  # fmt: skip
DielineFamily = Literal[
    "tuck-end", "mailer", "shipper", "tray", "auto-bottom", "two-piece", "sleeve", "pouch", "label", "rigid",
]  # fmt: skip

STORAGE_CONDITIONS = ("ambient", "chilled", "frozen")
StorageCondition = Literal["ambient", "chilled", "frozen"]

SALES_CHANNELS = ("retail_shelf", "ecomm_courier", "quick_commerce", "export")
SalesChannel = Literal["retail_shelf", "ecomm_courier", "quick_commerce", "export"]


class BrandKit(ApiModel):
    id: str
    name: str
    logo_asset_id: str | None = None
    palette: list[str]
    fonts: list[str]
    tone_words: list[str]
    guidelines_doc: str | None = None


class Dimensions(ApiModel):
    l_mm: JsNumber
    w_mm: JsNumber
    h_mm: JsNumber


class BriefStyle(ApiModel):
    minimalism: JsNumber
    mood_chips: list[str]
    reference_image_asset_id: str | None = None
    style_transfer_only: bool


class BriefCommercial(ApiModel):
    target_unit_cost_inr: JsNumber | None = None
    quantity_tiers: list[JsNumber]
    launch_date: str | None = None


class Clarification(ApiModel):
    question: str
    answer: str | None = None
    resolved_at: str | None = None


class Brief(BriefCommercial):
    """The product brief. The API checks briefs with BRIEF_SCHEMA (schema/brief.py), not this model."""

    product_name: str
    category: ProductCategory
    dimensions: Dimensions | None = None
    fill_volume_ml: JsNumber | None = None
    weight_g: JsNumber | None = None
    fragile: bool
    storage: StorageCondition
    channel: SalesChannel
    style: BriefStyle
    brand_kit_id: str | None = None
    free_text: str | None = None
    clarifications: list[Clarification]
