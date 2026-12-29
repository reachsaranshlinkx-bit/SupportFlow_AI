"""SupportFlow Development-Only Ticket Data Seeding CLI.

Seeds realistic e-commerce customers, orders, order items, support tickets,
and conversation message threads into the local development database (`supportflow_dev`).

Mandatory security guards:
1. settings.is_production must be False.
2. settings.ENVIRONMENT must be exactly 'development'.
3. Configured database name and active PostgreSQL `SELECT current_database()`
   must both strictly equal 'supportflow_dev'.
4. Target workspace must exist, not be soft-deleted, and have an active OWNER membership.
5. Dry-run by default: requires explicit `--apply` flag for database writes.
6. Transactions are rolled back on any error.
7. Fully idempotent: repeated execution reuses existing records without duplication.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

# Ensure backend root is on sys.path when invoked directly as a script
backend_root = str(Path(__file__).resolve().parent.parent.parent)
if backend_root not in sys.path:
    sys.path.insert(0, backend_root)

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DISALLOWED_PRODUCTION_DATABASES, Settings
from app.core.config import settings as default_settings
from app.db.session import async_session_factory
from app.models.customer import Customer, CustomerTier
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import (
    Order,
    OrderFulfillmentStatus,
    OrderItem,
    ShippingCarrier,
)
from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    MessageVisibility,
    Ticket,
    TicketCategory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
)
from app.models.user import User
from app.models.workspace import Workspace

logger = logging.getLogger("supportflow.cli.seed_tickets")

ALLOWED_DEV_DATABASE: Final[str] = "supportflow_dev"
FORBIDDEN_SEED_DATABASES: Final[frozenset[str]] = (
    DISALLOWED_PRODUCTION_DATABASES
    | frozenset({"supportflow", "supportflow_prod", "supportflow_staging"})
) - frozenset({ALLOWED_DEV_DATABASE})

DEFAULT_WORKSPACE_SLUG: Final[str] = "supportflow-dev"


class SeedError(RuntimeError):
    """Raised when a security guard, validation check, or seeding invariant fails."""


@dataclass(frozen=True)
class SeedResult:
    """Sanitized summary of seed execution."""

    workspace_id: uuid.UUID
    workspace_slug: str
    owner_user_id: uuid.UUID
    customers_created: int
    customers_reused: int
    orders_created: int
    orders_reused: int
    order_items_created: int
    tickets_created: int
    tickets_reused: int
    messages_created: int
    messages_reused: int
    is_dry_run: bool


# ---------------------------------------------------------------------------
# Synthetic Scenario Specifications (100% Synthetic E-Commerce Data)
# ---------------------------------------------------------------------------

SYNTHETIC_SCENARIOS: list[dict[str, Any]] = [
    {
        "customer": {
            "full_name": "Emily Watson",
            "email": "emily.watson.demo@supportflow.ai",
            "tier": CustomerTier.VIP,
            "phone": "+1 (555) 234-5678",
            "lifetime_orders": 8,
            "lifetime_spend_minor": 142000,
            "notes": "Long-time VIP customer; prefers email updates over phone.",
        },
        "order": {
            "order_number": "ORD-89211",
            "order_date_offset_days": -2,
            "delivered_date_offset_days": -1,
            "status": OrderFulfillmentStatus.DELIVERED,
            "total_minor": 14800,
            "tracking_number": "1Z9999999999999999",
            "carrier": ShippingCarrier.FEDEX,
            "shipping_name": "Emily Watson",
            "shipping_street": "742 Evergreen Terrace",
            "shipping_city": "Springfield",
            "shipping_state": "OR",
            "shipping_postal_code": "97477",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "APP-SWT-CSH-L-NVY",
                    "title": "100% Mongolian Cashmere Crewneck Sweater",
                    "variant": "Navy Blue / Large",
                    "quantity": 1,
                    "unit_price_minor": 14800,
                    "return_eligible": True,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1042",
            "subject": "Torn collar seam on cashmere sweater delivered yesterday",
            "status": TicketStatus.OPEN,
            "priority": TicketPriority.HIGH,
            "category": TicketCategory.DAMAGED_ITEM,
            "channel": CommunicationChannel.EMAIL,
            "sla_hours": 4,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "Emily Watson",
                    "author_avatar": "EW",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hello Support, I received my cashmere crewneck sweater yesterday "
                        "(Order #ORD-89211) and was very disappointed to find that the collar seam "
                        "has a 2-inch tear right out of the packaging. Could you please send a "
                        "replacement as soon as possible?"
                    ),
                    "created_offset_minutes": -120,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hi Emily, thank you for reaching out and we are truly sorry about the damaged sweater. "
                        "I have verified your order details and our fulfillment team is preparing an expedited "
                        "replacement for you."
                    ),
                    "created_offset_minutes": -60,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.INTERNAL,
                    "content": (
                        "Customer is VIP tier ($1,420 lifetime spend). Approved zero-cost replacement "
                        "shipment per policy KB-POL-03 without requiring return of damaged garment."
                    ),
                    "created_offset_minutes": -45,
                },
            ],
        },
    },
    {
        "customer": {
            "full_name": "Marcus Vance",
            "email": "marcus.vance.demo@supportflow.ai",
            "tier": CustomerTier.STANDARD,
            "phone": "+1 (555) 876-5432",
            "lifetime_orders": 3,
            "lifetime_spend_minor": 62000,
            "notes": "Coffee enthusiast; frequent kitchen gear purchaser.",
        },
        "order": {
            "order_number": "ORD-89190",
            "order_date_offset_days": -7,
            "delivered_date_offset_days": None,
            "status": OrderFulfillmentStatus.SHIPPED,
            "total_minor": 24500,
            "tracking_number": "9400111899562340991122",
            "carrier": ShippingCarrier.USPS,
            "shipping_name": "Marcus Vance",
            "shipping_street": "1204 Elm Street, Apt 3B",
            "shipping_city": "Seattle",
            "shipping_state": "WA",
            "shipping_postal_code": "98101",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "KIT-GRN-PRO-BLK",
                    "title": "Precision Burr Coffee Grinder 40mm",
                    "variant": "Matte Black",
                    "quantity": 1,
                    "unit_price_minor": 24500,
                    "return_eligible": True,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1041",
            "subject": "Tracking shows no movement for 6 days on Burr Grinder",
            "status": TicketStatus.PENDING,
            "priority": TicketPriority.NORMAL,
            "category": TicketCategory.DELIVERY_DELAY,
            "channel": CommunicationChannel.EMAIL,
            "sla_hours": 8,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "Marcus Vance",
                    "author_avatar": "MV",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "My order ORD-89190 has been stuck on 'In Transit to Next Facility' in "
                        "Chicago since November 14th. Can you please check if USPS lost the package?"
                    ),
                    "created_offset_minutes": -300,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hello Marcus, thanks for checking in. We have contacted USPS logistics to open "
                        "a trace inquiry on tracking 9400111899562340991122. We will follow up once carrier scans update."
                    ),
                    "created_offset_minutes": -180,
                },
            ],
        },
    },
    {
        "customer": {
            "full_name": "Sophia Chen",
            "email": "sophia.chen.demo@supportflow.ai",
            "tier": CustomerTier.STANDARD,
            "phone": "+1 (555) 345-6789",
            "lifetime_orders": 4,
            "lifetime_spend_minor": 48500,
            "notes": "Outdoor footwear buyer.",
        },
        "order": {
            "order_number": "ORD-89045",
            "order_date_offset_days": -14,
            "delivered_date_offset_days": -10,
            "status": OrderFulfillmentStatus.DELIVERED,
            "total_minor": 18500,
            "tracking_number": "1Z7777777777777777",
            "carrier": ShippingCarrier.UPS,
            "shipping_name": "Sophia Chen",
            "shipping_street": "500 Market St, Floor 12",
            "shipping_city": "San Francisco",
            "shipping_state": "CA",
            "shipping_postal_code": "94105",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "FTW-BTS-WTR-38-BRN",
                    "title": "Waterproof All-Weather Hiking Boots",
                    "variant": "Size 8 / Earth Brown",
                    "quantity": 1,
                    "unit_price_minor": 18500,
                    "return_eligible": True,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1040",
            "subject": "Need prepaid return label for wrong boot size exchange",
            "status": TicketStatus.OPEN,
            "priority": TicketPriority.NORMAL,
            "category": TicketCategory.RETURN_REFUND,
            "channel": CommunicationChannel.CHAT,
            "sla_hours": 12,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "Sophia Chen",
                    "author_avatar": "SC",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hi, I received my hiking boots from order ORD-89045, but they run a half size too "
                        "narrow. The item is brand new in box with tags attached. Could I get a return label to exchange for size 8.5?"
                    ),
                    "created_offset_minutes": -90,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hello Sophia! You are well within our 30-day return window. I am generating "
                        "a prepaid UPS return shipping label for your order right now."
                    ),
                    "created_offset_minutes": -30,
                },
            ],
        },
    },
    {
        "customer": {
            "full_name": "David Miller",
            "email": "david.miller.demo@supportflow.ai",
            "tier": CustomerTier.VIP,
            "phone": "+1 (555) 456-7890",
            "lifetime_orders": 14,
            "lifetime_spend_minor": 78000,
            "notes": "Monthly coffee bean recurring subscriber.",
        },
        "order": {
            "order_number": "ORD-89301",
            "order_date_offset_days": -1,
            "delivered_date_offset_days": None,
            "status": OrderFulfillmentStatus.PROCESSING,
            "total_minor": 4200,
            "tracking_number": "9400111899562340998877",
            "carrier": ShippingCarrier.USPS,
            "shipping_name": "David Miller",
            "shipping_street": "88 Pine Street, Suite 400",
            "shipping_city": "New York",
            "shipping_state": "NY",
            "shipping_postal_code": "10005",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "BEV-COF-ETH-2LB",
                    "title": "Single-Origin Ethiopian Yirgacheffe Beans",
                    "variant": "2 lb Bag / Whole Bean",
                    "quantity": 1,
                    "unit_price_minor": 4200,
                    "return_eligible": False,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1039",
            "subject": "Duplicate recurring charge on monthly bean subscription",
            "status": TicketStatus.OPEN,
            "priority": TicketPriority.URGENT,
            "category": TicketCategory.BILLING_ISSUE,
            "channel": CommunicationChannel.WEB,
            "sla_hours": 2,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "David Miller",
                    "author_avatar": "DM",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "I was billed twice on my credit card this morning for $42.00 under invoice "
                        "#ORD-89301. Please reverse the duplicate charge immediately."
                    ),
                    "created_offset_minutes": -45,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.INTERNAL,
                    "content": (
                        "Checked Stripe payment log: two auth intents fired within 800ms due to client "
                        "webhook double-fire. Initiated void on authorization auth_29482."
                    ),
                    "created_offset_minutes": -15,
                },
            ],
        },
    },
    {
        "customer": {
            "full_name": "Elena Rostova",
            "email": "elena.rostova.demo@supportflow.ai",
            "tier": CustomerTier.STANDARD,
            "phone": "+1 (555) 567-8901",
            "lifetime_orders": 2,
            "lifetime_spend_minor": 19500,
            "notes": "New buyer; artisan homeware interest.",
        },
        "order": {
            "order_number": "ORD-89350",
            "order_date_offset_days": -1,
            "delivered_date_offset_days": None,
            "status": OrderFulfillmentStatus.UNFULFILLED,
            "total_minor": 8900,
            "tracking_number": None,
            "carrier": ShippingCarrier.FEDEX,
            "shipping_name": "Elena Rostova",
            "shipping_street": "350 Fifth Avenue",
            "shipping_city": "New York",
            "shipping_state": "NY",
            "shipping_postal_code": "10118",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "KIT-POUR-SET-WHT",
                    "title": "Ceramic Pour-Over Coffee Dripper + Glass Carafe Set",
                    "variant": "Matte White Ceramic",
                    "quantity": 1,
                    "unit_price_minor": 8900,
                    "return_eligible": True,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1038",
            "subject": "Request to cancel unfulfilled pour-over set order",
            "status": TicketStatus.RESOLVED,
            "priority": TicketPriority.LOW,
            "category": TicketCategory.ORDER_CANCELLATION,
            "channel": CommunicationChannel.WEB,
            "sla_hours": 24,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "Elena Rostova",
                    "author_avatar": "ER",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "I accidentally ordered two carafe sets. Can you cancel ORD-89350 before it ships?"
                    ),
                    "created_offset_minutes": -480,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hello Elena, your cancellation request has been processed successfully. Your "
                        "payment of $89.00 has been released and will appear back on your card within 2-3 business days."
                    ),
                    "created_offset_minutes": -360,
                },
            ],
        },
    },
    {
        "customer": {
            "full_name": "James Wilson",
            "email": "james.wilson.demo@supportflow.ai",
            "tier": CustomerTier.WHOLESALE,
            "phone": "+1 (555) 678-9012",
            "lifetime_orders": 7,
            "lifetime_spend_minor": 340000,
            "notes": "Studio audio hardware accounts.",
        },
        "order": {
            "order_number": "ORD-86102",
            "order_date_offset_days": -120,
            "delivered_date_offset_days": -116,
            "status": OrderFulfillmentStatus.DELIVERED,
            "total_minor": 19900,
            "tracking_number": "1Z8888888888888888",
            "carrier": ShippingCarrier.UPS,
            "shipping_name": "James Wilson",
            "shipping_street": "1600 Amphitheatre Parkway",
            "shipping_city": "Mountain View",
            "shipping_state": "CA",
            "shipping_postal_code": "94043",
            "shipping_country": "US",
            "items": [
                {
                    "sku": "AUD-HPH-PRO-GRY",
                    "title": "Noise-Cancelling Wireless Studio Headphones",
                    "variant": "Space Gray / Active NC",
                    "quantity": 1,
                    "unit_price_minor": 19900,
                    "return_eligible": False,
                }
            ],
        },
        "ticket": {
            "display_id": "TKT-1037",
            "subject": "Left audio channel intermittently cuts out on studio headphones",
            "status": TicketStatus.CLOSED,
            "priority": TicketPriority.NORMAL,
            "category": TicketCategory.WARRANTY_CLAIM,
            "channel": CommunicationChannel.EMAIL,
            "sla_hours": 48,
            "messages": [
                {
                    "author_type": MessageAuthorType.CUSTOMER,
                    "author_name": "James Wilson",
                    "author_avatar": "JW",
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "The left ear cup on my studio headphones purchased in July has developed an intermittent "
                        "audio cutout. The device is in pristine condition. I would like to initiate warranty service."
                    ),
                    "created_offset_minutes": -1440,
                },
                {
                    "author_type": MessageAuthorType.AGENT,
                    "visibility": MessageVisibility.PUBLIC,
                    "content": (
                        "Hello James, your 1-year hardware warranty is active. I have issued RMA #RMA-40291 "
                        "and emailed your prepaid shipping label for warranty inspection."
                    ),
                    "created_offset_minutes": -1200,
                },
            ],
        },
    },
]


# ---------------------------------------------------------------------------
# Security & Safety Guards
# ---------------------------------------------------------------------------


def validate_development_settings(settings_obj: Settings) -> None:
    """Enforce strict configuration guards before connecting to any database."""
    if settings_obj.is_production:
        raise SeedError(
            "Security guard failure: ticket data seeding is strictly forbidden when is_production is True."
        )

    env_normalized = (settings_obj.ENVIRONMENT or "").strip().lower()
    if env_normalized != "development":
        raise SeedError(
            f"Security guard failure: ENVIRONMENT must be 'development', got '{settings_obj.ENVIRONMENT}'."
        )

    db_url = settings_obj.get_database_url()
    configured_db = (db_url.database or "").strip().lower()
    if (
        configured_db in FORBIDDEN_SEED_DATABASES
        or configured_db != ALLOWED_DEV_DATABASE
    ):
        raise SeedError(
            f"Security guard failure: configured database '{db_url.database}' is not permitted. "
            f"Seeding only allows '{ALLOWED_DEV_DATABASE}'."
        )


async def verify_active_database(session: AsyncSession) -> str:
    """Verify the actual database catalog on the active SQLAlchemy connection."""
    result = await session.execute(text("SELECT current_database();"))
    current_db = result.scalar_one_or_none()

    if not isinstance(current_db, str) or not current_db.strip():
        raise SeedError(
            "Security guard failure: could not determine active database via current_database()."
        )

    normalized_db = current_db.strip().lower()
    if (
        normalized_db in FORBIDDEN_SEED_DATABASES
        or normalized_db != ALLOWED_DEV_DATABASE
    ):
        raise SeedError(
            f"Security guard failure: active connection database '{current_db}' is forbidden. "
            f"Expected '{ALLOWED_DEV_DATABASE}'."
        )

    return normalized_db


async def resolve_target_workspace_and_owner(
    session: AsyncSession, slug: str
) -> tuple[Workspace, User]:
    """Find the target workspace and its verified active owner."""
    ws_stmt = (
        select(Workspace)
        .where(Workspace.slug == slug.strip().lower())
        .where(Workspace.deleted_at.is_(None))
    )
    workspace = (await session.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        raise SeedError(f"Target workspace '{slug}' does not exist or is soft-deleted.")

    # Find active owner membership
    mem_stmt = (
        select(WorkspaceMembership, User)
        .join(User, User.id == WorkspaceMembership.user_id)
        .where(WorkspaceMembership.workspace_id == workspace.id)
        .where(WorkspaceMembership.role == WorkspaceRole.OWNER)
        .where(WorkspaceMembership.status == MembershipStatus.ACTIVE)
        .where(User.deleted_at.is_(None))
        .where(User.is_active.is_(True))
    )
    membership_row = (await session.execute(mem_stmt)).first()
    if membership_row is None:
        raise SeedError(
            f"Workspace '{slug}' does not have an active, non-deleted owner user."
        )

    _, owner_user = membership_row
    return workspace, owner_user


# ---------------------------------------------------------------------------
# Core Seeding Logic
# ---------------------------------------------------------------------------


async def run_seed(
    settings_obj: Settings,
    session_factory: Any = async_session_factory,
    apply: bool = False,
    slug: str = DEFAULT_WORKSPACE_SLUG,
) -> SeedResult:
    """Execute idempotent ticket data seeding with full safety guards."""
    validate_development_settings(settings_obj)

    async with session_factory() as session:
        await verify_active_database(session)
        workspace, owner_user = await resolve_target_workspace_and_owner(session, slug)

        now = datetime.now(UTC)

        customers_created = 0
        customers_reused = 0
        orders_created = 0
        orders_reused = 0
        order_items_created = 0
        tickets_created = 0
        tickets_reused = 0
        messages_created = 0
        messages_reused = 0

        # In dry-run mode, we do NOT execute actual database writes
        if not apply:
            for scenario in SYNTHETIC_SCENARIOS:
                c_data = scenario["customer"]
                o_data = scenario["order"]
                t_data = scenario["ticket"]

                # Check customer existence
                c_stmt = (
                    select(Customer)
                    .where(Customer.workspace_id == workspace.id)
                    .where(func.lower(Customer.email) == c_data["email"].lower())
                    .where(Customer.deleted_at.is_(None))
                )
                existing_c = (await session.execute(c_stmt)).scalar_one_or_none()
                if existing_c is not None:
                    customers_reused += 1
                else:
                    customers_created += 1

                # Check order existence
                o_stmt = (
                    select(Order)
                    .where(Order.workspace_id == workspace.id)
                    .where(Order.order_number == o_data["order_number"])
                )
                existing_o = (await session.execute(o_stmt)).scalar_one_or_none()
                if existing_o is not None:
                    orders_reused += 1
                else:
                    orders_created += 1
                    order_items_created += len(o_data["items"])

                # Check ticket existence
                t_stmt = (
                    select(Ticket)
                    .where(Ticket.workspace_id == workspace.id)
                    .where(Ticket.display_id == t_data["display_id"])
                    .where(Ticket.deleted_at.is_(None))
                )
                existing_t = (await session.execute(t_stmt)).scalar_one_or_none()
                if existing_t is not None:
                    tickets_reused += 1
                else:
                    tickets_created += 1
                    messages_created += len(t_data["messages"])

            return SeedResult(
                workspace_id=workspace.id,
                workspace_slug=workspace.slug,
                owner_user_id=owner_user.id,
                customers_created=customers_created,
                customers_reused=customers_reused,
                orders_created=orders_created,
                orders_reused=orders_reused,
                order_items_created=order_items_created,
                tickets_created=tickets_created,
                tickets_reused=tickets_reused,
                messages_created=messages_created,
                messages_reused=messages_reused,
                is_dry_run=True,
            )

        # -------------------------------------------------------------------
        # Apply Mode: Execute in atomic transaction
        # -------------------------------------------------------------------
        try:
            for scenario in SYNTHETIC_SCENARIOS:
                c_data = scenario["customer"]
                o_data = scenario["order"]
                t_data = scenario["ticket"]

                # 1. Ensure Customer
                c_stmt = (
                    select(Customer)
                    .where(Customer.workspace_id == workspace.id)
                    .where(func.lower(Customer.email) == c_data["email"].lower())
                    .where(Customer.deleted_at.is_(None))
                )
                customer = (await session.execute(c_stmt)).scalar_one_or_none()
                if customer is None:
                    customer = Customer(
                        workspace_id=workspace.id,
                        full_name=c_data["full_name"],
                        email=c_data["email"],
                        phone=c_data.get("phone"),
                        tier=c_data["tier"],
                        lifetime_orders=c_data["lifetime_orders"],
                        lifetime_spend_minor=c_data["lifetime_spend_minor"],
                        member_since=now - timedelta(days=180),
                        notes=c_data.get("notes"),
                    )
                    session.add(customer)
                    await session.flush()
                    customers_created += 1
                else:
                    customers_reused += 1

                # 2. Ensure Order
                o_stmt = (
                    select(Order)
                    .where(Order.workspace_id == workspace.id)
                    .where(Order.order_number == o_data["order_number"])
                )
                order = (await session.execute(o_stmt)).scalar_one_or_none()
                if order is None:
                    order_date = now + timedelta(days=o_data["order_date_offset_days"])
                    delivered_date = (
                        now + timedelta(days=o_data["delivered_date_offset_days"])
                        if o_data.get("delivered_date_offset_days") is not None
                        else None
                    )
                    order = Order(
                        workspace_id=workspace.id,
                        customer_id=customer.id,
                        order_number=o_data["order_number"],
                        order_date=order_date,
                        delivered_date=delivered_date,
                        status=o_data["status"],
                        total_minor=o_data["total_minor"],
                        tracking_number=o_data.get("tracking_number"),
                        carrier=o_data.get("carrier"),
                        shipping_name=o_data.get("shipping_name"),
                        shipping_street=o_data.get("shipping_street"),
                        shipping_city=o_data.get("shipping_city"),
                        shipping_state=o_data.get("shipping_state"),
                        shipping_postal_code=o_data.get("shipping_postal_code"),
                        shipping_country=o_data.get("shipping_country"),
                    )
                    session.add(order)
                    await session.flush()
                    orders_created += 1

                    for item_data in o_data["items"]:
                        item = OrderItem(
                            order_id=order.id,
                            sku=item_data["sku"],
                            title=item_data["title"],
                            variant=item_data.get("variant"),
                            quantity=item_data["quantity"],
                            unit_price_minor=item_data["unit_price_minor"],
                            return_eligible=item_data.get("return_eligible", False),
                        )
                        session.add(item)
                        order_items_created += 1
                    await session.flush()
                else:
                    orders_reused += 1

                # 3. Ensure Ticket
                t_stmt = (
                    select(Ticket)
                    .where(Ticket.workspace_id == workspace.id)
                    .where(Ticket.display_id == t_data["display_id"])
                    .where(Ticket.deleted_at.is_(None))
                )
                ticket = (await session.execute(t_stmt)).scalar_one_or_none()
                if ticket is None:
                    sla_deadline = now + timedelta(hours=t_data["sla_hours"])
                    if t_data["messages"]:
                        min_msg_offset = min(
                            m["created_offset_minutes"] for m in t_data["messages"]
                        )
                        ticket_created_at = now + timedelta(
                            minutes=min(0, min_msg_offset) - 1
                        )
                    else:
                        ticket_created_at = now
                    ticket = Ticket(
                        workspace_id=workspace.id,
                        customer_id=customer.id,
                        order_id=order.id,
                        assigned_agent_id=owner_user.id,
                        display_id=t_data["display_id"],
                        subject=t_data["subject"],
                        status=t_data["status"],
                        priority=t_data["priority"],
                        category=t_data["category"],
                        channel=t_data["channel"],
                        sla_deadline=sla_deadline,
                    )
                    ticket.created_at = ticket_created_at
                    session.add(ticket)
                    await session.flush()
                    tickets_created += 1

                    # 4. Create Messages for this ticket
                    for m_data in t_data["messages"]:
                        msg_created_at = now + timedelta(
                            minutes=m_data["created_offset_minutes"]
                        )
                        author_type = m_data["author_type"]
                        if author_type == MessageAuthorType.CUSTOMER:
                            author_customer_id = customer.id
                            author_user_id = None
                            author_name = (
                                m_data.get("author_name") or customer.full_name
                            )
                            author_avatar = m_data.get("author_avatar") or "CU"
                        elif author_type == MessageAuthorType.AGENT:
                            author_customer_id = None
                            author_user_id = owner_user.id
                            author_name = owner_user.full_name
                            author_avatar = "AR"
                        else:
                            author_customer_id = None
                            author_user_id = None
                            author_name = "SupportFlow System"
                            author_avatar = "SF"

                        msg = TicketMessage(
                            workspace_id=workspace.id,
                            ticket_id=ticket.id,
                            author_type=author_type,
                            author_name=author_name,
                            author_avatar=author_avatar,
                            author_customer_id=author_customer_id,
                            author_user_id=author_user_id,
                            visibility=m_data["visibility"],
                            content=m_data["content"],
                        )
                        # Override created_at for realistic chronological conversation timestamps
                        msg.created_at = msg_created_at
                        session.add(msg)
                        messages_created += 1

                    await session.flush()
                else:
                    tickets_reused += 1

            await session.commit()

            return SeedResult(
                workspace_id=workspace.id,
                workspace_slug=workspace.slug,
                owner_user_id=owner_user.id,
                customers_created=customers_created,
                customers_reused=customers_reused,
                orders_created=orders_created,
                orders_reused=orders_reused,
                order_items_created=order_items_created,
                tickets_created=tickets_created,
                tickets_reused=tickets_reused,
                messages_created=messages_created,
                messages_reused=messages_reused,
                is_dry_run=False,
            )
        except Exception:
            await session.rollback()
            raise


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build command-line interface argument parser."""
    parser = argparse.ArgumentParser(
        prog="seed_tickets",
        description="Seed development customer support tickets, orders, and messages in supportflow_dev.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Actually apply changes to the development database. Default is dry-run.",
    )
    parser.add_argument(
        "--slug",
        type=str,
        default=DEFAULT_WORKSPACE_SLUG,
        help=f"Target workspace slug (default: '{DEFAULT_WORKSPACE_SLUG}').",
    )
    return parser


async def async_main() -> None:
    """Async main routine."""
    parser = build_parser()
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    try:
        result = await run_seed(
            settings_obj=default_settings,
            session_factory=async_session_factory,
            apply=args.apply,
            slug=args.slug,
        )

        mode_label = (
            "DRY-RUN (Simulated — No database writes applied)"
            if result.is_dry_run
            else "APPLIED (Database writes committed)"
        )
        print("\n" + "=" * 70)
        print(f" SupportFlow Development Ticket Data Seeding — {mode_label}")
        print("=" * 70)
        print(f" Workspace ID:         {result.workspace_id}")
        print(f" Workspace Slug:       {result.workspace_slug}")
        print(f" Assigned Owner ID:    {result.owner_user_id}")
        print("-" * 70)
        print(
            f" Customers:            {result.customers_created} created, {result.customers_reused} reused"
        )
        print(
            f" Orders:               {result.orders_created} created, {result.orders_reused} reused"
        )
        print(f" Order Items:          {result.order_items_created} created")
        print(
            f" Tickets:              {result.tickets_created} created, {result.tickets_reused} reused"
        )
        print(
            f" Messages:             {result.messages_created} created, {result.messages_reused} reused"
        )
        print("=" * 70)

        if result.is_dry_run:
            print("To commit these records to 'supportflow_dev', run with --apply:\n")
            print("  python -m app.cli.seed_tickets --apply\n")
        else:
            print("Records successfully committed to 'supportflow_dev'.\n")

    except SeedError as err:
        print(f"\n[ERROR] Seeding aborted by security guard: {err}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - CLI boundary handles unexpected failures.
        print(f"\n[ERROR] Unexpected error during seeding: {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    """CLI execution entrypoint."""
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
