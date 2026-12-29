"""SupportFlow Domain Models."""

from app.models.customer import Customer, CustomerTier
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_archive_purge_approval import (
    KnowledgeArchivePurgeApproval,
    KnowledgeArchivePurgeApprovalStatus,
    KnowledgeArchivePurgeOperation,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import (
    Order,
    OrderFulfillmentStatus,
    OrderItem,
    ShippingCarrier,
)
from app.models.platform_operator import (
    PlatformOperatorAuditEvent,
    PlatformOperatorAuditEventType,
    PlatformOperatorGrant,
    PlatformOperatorIdentity,
    PlatformOperatorPermission,
)
from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    MessageVisibility,
    Ticket,
    TicketAttachment,
    TicketCategory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
)
from app.models.token import RefreshToken
from app.models.user import User
from app.models.workspace import Workspace

__all__ = [
    "CommunicationChannel",
    "Customer",
    "CustomerTier",
    "DocumentChunk",
    "KnowledgeArchivePurgeApproval",
    "KnowledgeArchivePurgeApprovalStatus",
    "KnowledgeArchivePurgeOperation",
    "KnowledgeBase",
    "KnowledgeDocument",
    "KnowledgeDocumentStatus",
    "KnowledgeDocumentUploadArchiveBatch",
    "KnowledgeDocumentUploadArchiveBatchStatus",
    "KnowledgeDocumentUploadArchiveEvent",
    "KnowledgeDocumentUploadArchiveEventType",
    "KnowledgeDocumentUploadArchiveItem",
    "KnowledgeDocumentUploadOperation",
    "KnowledgeDocumentUploadOperationStatus",
    "KnowledgeDocumentVersion",
    "KnowledgeIngestionJob",
    "KnowledgeIngestionJobStatus",
    "KnowledgeProcessingStatus",
    "KnowledgeSourceType",
    "MembershipStatus",
    "MessageAuthorType",
    "MessageVisibility",
    "Order",
    "OrderFulfillmentStatus",
    "OrderItem",
    "PlatformOperatorAuditEvent",
    "PlatformOperatorAuditEventType",
    "PlatformOperatorGrant",
    "PlatformOperatorIdentity",
    "PlatformOperatorPermission",
    "RefreshToken",
    "ShippingCarrier",
    "Ticket",
    "TicketAttachment",
    "TicketCategory",
    "TicketMessage",
    "TicketPriority",
    "TicketStatus",
    "User",
    "Workspace",
    "WorkspaceMembership",
    "WorkspaceRole",
]
