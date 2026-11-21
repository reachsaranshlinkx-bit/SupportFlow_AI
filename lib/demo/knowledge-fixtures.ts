/**
 * SupportFlow AI — Synthetic E-Commerce Knowledge Base Fixtures
 *
 * Ground-truth policy documents designed to back the AI investigation citations
 * and human-in-the-loop review flows in SupportFlow AI.
 *
 * All records are synthetic demo fixtures.
 */

import { PolicyDocument } from './types';

export const DEMO_POLICY_DOCUMENTS: PolicyDocument[] = [
  // --------------------------------------------------------------------------
  // Document 1: Damaged & Defective Goods Policy (Cited by TKT-1042)
  // --------------------------------------------------------------------------
  {
    id: 'KB-POL-03',
    slug: 'damaged-goods',
    title: 'Damaged and Defective Goods Policy',
    category: 'damaged_goods',
    categoryLabel: 'Damaged Goods',
    version: '2026.1',
    status: 'published',
    effectiveDate: '2026-01-01',
    updatedDate: '2026-02-15',
    author: 'Compliance & Quality Assurance Team',
    summary:
      'Procedures and criteria for handling items arriving damaged in transit or bearing manufacturing textile defects, including zero-cost replacement dispatch and photographic verification standards.',
    tags: ['damages', 'photo-proof', 'replacement', 'cashmere', 'carrier-claim', 'no-return'],
    sections: [
      {
        sectionNumber: 'Section 3.1',
        title: 'Customer Inspection Window and Initial Notification',
        content:
          'Customers are requested to inspect merchandise upon delivery. Physical defects, tearing, puncture marks, or structural unravelling must be reported within 48 hours of carrier delivery confirmation to ensure eligibility for streamlined no-return replacement.',
      },
      {
        sectionNumber: 'Section 3.2',
        title: 'Immediate Replacement for In-Transit Damage',
        content:
          'If an item arrives with manufacturing defects or shipping damage verified by photographic evidence within 48 hours of delivery, SupportFlow authorizes immediate replacement without requiring physical return of the damaged unit.',
      },
      {
        sectionNumber: 'Section 3.3',
        title: 'Photo Verification Standards & Accepted Media',
        content:
          'To prevent fraudulent claims while maintaining low friction for verified shoppers, customers must submit clear digital photographs demonstrating the defect, the garment tag, and the shipping parcel label. Acceptable file formats include JPEG, PNG, and HEIC.',
      },
      {
        sectionNumber: 'Section 3.4',
        title: 'High-Value Financial Delegation Thresholds',
        content:
          'Standard frontline agents and autonomous resolution systems may dispatch replacements valued up to $100.00 minor currency equivalent. Any replacement or refund proposal exceeding $100.00 requires formal human-in-the-loop supervisor sign-off before dispatch.',
      },
    ],
    versionHistory: [
      {
        version: '2026.1',
        effectiveDate: '2026-01-01',
        updatedDate: '2026-02-15',
        summary: 'Updated Section 3.2 with streamlined zero-cost replacement language and clarified $100 supervisor limit.',
        author: 'Sarah Jenkins (VP Customer Ops)',
      },
      {
        version: '2025.3',
        effectiveDate: '2025-07-01',
        updatedDate: '2025-07-01',
        summary: 'Initial release of photographic evidence requirements for luxury apparel.',
        author: 'Compliance Team',
      },
    ],
    relatedTicketIds: ['tkt_1042'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 2: VIP Customer Courtesy Guidelines (Cited by TKT-1042)
  // --------------------------------------------------------------------------
  {
    id: 'KB-VIP-01',
    slug: 'vip-courtesy',
    title: 'VIP Tier Customer Courtesy Guidelines',
    category: 'vip_courtesy',
    categoryLabel: 'VIP Customer Care',
    version: '2025.4',
    status: 'published',
    effectiveDate: '2025-10-01',
    updatedDate: '2026-01-10',
    author: 'Customer Experience Leadership',
    summary:
      'Special accommodations, expedited courier upgrades, and high-priority resolution protocols dedicated to SupportFlow VIP shoppers.',
    tags: ['vip', 'loyalty', 'expedited-shipping', 'courtesy-credit', 'priority-routing'],
    sections: [
      {
        sectionNumber: 'Section 1.1',
        title: 'VIP Tier Qualification Standards',
        content:
          'Customers maintaining over $1,000.00 in annual net spend or 5+ completed orders qualify for VIP status, entitling them to priority queue dispatch, dedicated support routing, and extended return courtesies.',
      },
      {
        sectionNumber: 'Section 1.2',
        title: 'Queue Routing and SLA Deadlines',
        content:
          'VIP customer tickets are flagged with elevated triage urgency and must receive a first substantive response within 60 minutes during standard operating windows.',
      },
      {
        sectionNumber: 'Section 1.4',
        title: 'Expedited Courier Upgrades',
        content:
          'VIP tier customers experiencing defective item arrivals are eligible for automatic courier priority upgrade to 2-Day Air at no additional charge.',
      },
    ],
    versionHistory: [
      {
        version: '2025.4',
        effectiveDate: '2025-10-01',
        updatedDate: '2026-01-10',
        summary: 'Added Section 1.4 2-Day Air courtesy upgrade for damaged luxury merchandise.',
        author: 'Elena Vance (Director of CX)',
      },
    ],
    relatedTicketIds: ['tkt_1042'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 3: Lost in Transit Resolution Protocol (Cited by TKT-1041)
  // --------------------------------------------------------------------------
  {
    id: 'KB-SHP-02',
    slug: 'lost-in-transit',
    title: 'Lost in Transit Resolution Protocol',
    category: 'shipping_delivery',
    categoryLabel: 'Shipping & Delivery',
    version: '2026.1',
    status: 'published',
    effectiveDate: '2026-01-15',
    updatedDate: '2026-02-01',
    author: 'Logistics & Carrier Relations',
    summary:
      'Mandatory operating guidelines for handling stalled carrier scans, filing carrier traces with UPS/FedEx, and releasing high-value replacement inventory.',
    tags: ['lost-package', 'carrier-stall', 'tracking', 'tracer', 'appliance', 'ups', 'fedex'],
    sections: [
      {
        sectionNumber: 'Section 4.1',
        title: 'Carrier Scan Stall Thresholds',
        content:
          'When carrier tracking displays no scanning activity for 96 consecutive hours beyond the estimated delivery date, SupportFlow files an automated carrier trace and authorizes immediate reshipment or refund after a 24-hour verification window.',
      },
      {
        sectionNumber: 'Section 4.2',
        title: '24-Hour Courier Investigation Tracers',
        content:
          'Before executing irreversible financial refunds or second inventory dispatches, a formal carrier tracer inquiry must be submitted via the carrier API to verify whether the package was misrouted or damaged in hub operations.',
      },
      {
        sectionNumber: 'Section 4.3',
        title: 'High-Value Appliance Transit Safeguards',
        content:
          'Due to elevated unit costs and restocking complexities, high-value consumer appliances exceeding $200.00 require supervisor sign-off prior to releasing a second replacement order.',
      },
    ],
    versionHistory: [
      {
        version: '2026.1',
        effectiveDate: '2026-01-15',
        updatedDate: '2026-02-01',
        summary: 'Reduced carrier scan stall threshold from 120 hours to 96 hours to improve customer retention.',
        author: 'Logistics Team',
      },
    ],
    relatedTicketIds: ['tkt_1041'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 4: 30-Day Return & Size Exchange Policy (Cited by TKT-1040)
  // --------------------------------------------------------------------------
  {
    id: 'KB-RET-01',
    slug: 'returns-exchanges',
    title: '30-Day Return and Size Exchange Policy',
    category: 'returns_refunds',
    categoryLabel: 'Returns & Refunds',
    version: '2026.1',
    status: 'published',
    effectiveDate: '2026-01-01',
    updatedDate: '2026-01-20',
    author: 'Store Operations & Returns Management',
    summary:
      'Customer return windows, size exchange authorizations, prepaid shipping label generation, and footwear packaging condition standards.',
    tags: ['returns', 'size-exchange', 'footwear', 'prepaid-label', '30-days', 'usps'],
    sections: [
      {
        sectionNumber: 'Section 2.1',
        title: 'Apparel and Footwear Exchanges',
        content:
          'Customers may exchange unworn footwear with original packaging within 30 days of delivery. SupportFlow provides free return shipping labels for all domestic size exchanges.',
      },
      {
        sectionNumber: 'Section 2.2',
        title: 'Merchandise Condition and Original Packaging',
        content:
          'Returned footwear must include the original manufacturer box, tissue wrapping, and all accompanying accessories. Scuffed soles or worn insoles will be assessed a 15% refurbishment fee or returned to sender.',
      },
      {
        sectionNumber: 'Section 2.3',
        title: 'Prepaid Return Label Generation and Hold Windows',
        content:
          'SupportFlow issues prepaid USPS Return Service labels directly to the customer email. Replacement size units are reserved in inventory for a maximum of 14 calendar days awaiting initial carrier induction scan.',
      },
    ],
    versionHistory: [
      {
        version: '2026.1',
        effectiveDate: '2026-01-01',
        updatedDate: '2026-01-20',
        summary: 'Standardized size exchange procedures across all footwear SKUs.',
        author: 'Returns Team',
      },
    ],
    relatedTicketIds: ['tkt_1040'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 5: Payment Gateway & Duplicate Billing (Cited by TKT-1039)
  // --------------------------------------------------------------------------
  {
    id: 'KB-BIL-01',
    slug: 'duplicate-billing',
    title: 'Payment Gateway and Duplicate Billing Protocols',
    category: 'billing',
    categoryLabel: 'Billing & Payments',
    version: '2025.3',
    status: 'published',
    effectiveDate: '2025-08-15',
    updatedDate: '2025-11-20',
    author: 'Finance & Fraud Operations',
    summary:
      'Remediation protocols for duplicate credit card charges resulting from checkout session timeouts, idempotency collision resolution, and instant automated voids.',
    tags: ['billing', 'duplicate-charge', 'stripe', 'void', 'gateway-timeout', 'refund'],
    sections: [
      {
        sectionNumber: 'Section 1.1',
        title: 'Checkout Session Idempotency Collisions',
        content:
          'Network latency or accidental double-clicking during payment submission can occasionally submit twin charge requests before the gateway idempotency lock completes.',
      },
      {
        sectionNumber: 'Section 1.2',
        title: 'Immediate Void for Idempotency Collision',
        content:
          'When two identical charges occur within a 60-second window on a single user checkout session, customer support agents are authorized to immediately void the redundant charge without manager escalation.',
      },
      {
        sectionNumber: 'Section 1.3',
        title: 'Bank Statement Reflection Timelines',
        content:
          'Voided authorizations are released immediately at the gateway level. Customers should be advised that bank pending statements typically reflect clearance within 24 to 72 business hours depending on the issuing institution.',
      },
    ],
    versionHistory: [
      {
        version: '2025.3',
        effectiveDate: '2025-08-15',
        updatedDate: '2025-11-20',
        summary: 'Authorized automated agent voiding for twin charges within 60 seconds.',
        author: 'Finance Ops',
      },
    ],
    relatedTicketIds: ['tkt_1039'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 6: Order Cancellation Windows & Procedures (Cited by TKT-1038)
  // --------------------------------------------------------------------------
  {
    id: 'KB-CAN-01',
    slug: 'order-cancellation',
    title: 'Order Cancellation Windows and Procedures',
    category: 'cancellation',
    categoryLabel: 'Order Cancellation',
    version: '2026.1',
    status: 'published',
    effectiveDate: '2026-01-01',
    updatedDate: '2026-02-10',
    author: 'Fulfillment & Order Management',
    summary:
      'Pre-fulfillment cancellation limits, automated warehouse pick-list intercept integration, and customer refund guarantees prior to shipment dispatch.',
    tags: ['cancellation', 'pre-dispatch', 'warehouse-lock', 'instant-refund', '60-minute-window'],
    sections: [
      {
        sectionNumber: 'Section 1.1',
        title: 'Pre-Fulfillment Cancellation Guarantee',
        content:
          'Orders in unfulfilled status submitted within 60 minutes of request are eligible for instant cancellation and full refund without restocking fees.',
      },
      {
        sectionNumber: 'Section 1.2',
        title: 'Automated Warehouse Intercept Protocol',
        content:
          'When an agent or autonomous resolution triggers a cancellation, the system immediately invokes the warehouse fulfillment API to lock the order status and block pick-pack slip generation.',
      },
      {
        sectionNumber: 'Section 1.3',
        title: 'Post-Fulfillment Cancellation Handling',
        content:
          'If an order has already entered packing or manifest staging, the order cannot be intercepted in warehouse. The customer must be provided return instructions upon delivery per KB-RET-01.',
      },
    ],
    versionHistory: [
      {
        version: '2026.1',
        effectiveDate: '2026-01-01',
        updatedDate: '2026-02-10',
        summary: 'Clarified 60-minute pre-fulfillment SLA and automated WMS locking.',
        author: 'Fulfillment Team',
      },
    ],
    relatedTicketIds: ['tkt_1038'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 7: 1-Year Limited Hardware Warranty Terms (Cited by TKT-1037)
  // --------------------------------------------------------------------------
  {
    id: 'KB-WAR-01',
    slug: 'hardware-warranty',
    title: '1-Year Limited Hardware Warranty Terms',
    category: 'warranty',
    categoryLabel: 'Hardware Warranty',
    version: '2025.2',
    status: 'published',
    effectiveDate: '2025-06-01',
    updatedDate: '2025-12-05',
    author: 'Hardware Engineering & Warranty Service',
    summary:
      'Manufacturer hardware warranty scope for consumer electronics, battery charge retention degradation standards, diagnostic troubleshooting, and warranty replacement RMA authorization.',
    tags: ['warranty', 'headphones', 'battery', 'rma', 'hardware', '1-year-coverage'],
    sections: [
      {
        sectionNumber: 'Section 5.1',
        title: 'Manufacturer Defect Coverage Scope',
        content:
          'SupportFlow electronics carry a comprehensive 12-month manufacturer defect warranty covering internal driver failure, bluetooth connectivity loss, and structural assembly defects resulting from standard consumer usage.',
      },
      {
        sectionNumber: 'Section 5.2',
        title: 'Internal Battery Degradation',
        content:
          'SupportFlow covers battery capacity retention below 50% within 12 months of purchase date, provided normal usage guidelines have been followed.',
      },
      {
        sectionNumber: 'Section 5.3',
        title: 'Warranty RMA Authorization and Value Thresholds',
        content:
          'Following completion of mandatory diagnostic steps (cable swap, factory reset), agents may authorize warranty replacement RMA. Items exceeding $150.00 unit value route to a supervisor for final dispatch confirmation.',
      },
    ],
    versionHistory: [
      {
        version: '2025.2',
        effectiveDate: '2025-06-01',
        updatedDate: '2025-12-05',
        summary: 'Added explicit battery cell retention benchmark (< 50% capacity within 1 year).',
        author: 'Hardware QA',
      },
    ],
    relatedTicketIds: ['tkt_1037'],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 8: Final Sale & Non-Returnable Goods Exceptions
  // --------------------------------------------------------------------------
  {
    id: 'KB-RET-02',
    slug: 'final-sale-exceptions',
    title: 'Final Sale and Non-Returnable Goods Exceptions',
    category: 'returns_refunds',
    categoryLabel: 'Returns & Refunds',
    version: '2026.1',
    status: 'under_review',
    effectiveDate: '2026-03-01',
    updatedDate: '2026-02-18',
    author: 'Merchandising & Compliance',
    summary:
      'Special non-returnable categories including custom-embossed leather, intimate apparel, consumables, and clearance items with hygiene seals.',
    tags: ['final-sale', 'perishable', 'clearance', 'hygiene', 'exceptions'],
    sections: [
      {
        sectionNumber: 'Section 1.1',
        title: 'Perishable Goods Exclusions',
        content:
          'Coffee beans, food ingredients, and perishable culinary products cannot be accepted for return due to food safety and health regulations, unless reported damaged upon arrival.',
      },
      {
        sectionNumber: 'Section 1.2',
        title: 'Personal Care and Intimate Apparel Hygiene Seals',
        content:
          'Garments featuring intact protective hygiene liners may be returned within standard windows. Breaking or tampering with hygiene seals voids return eligibility.',
      },
    ],
    versionHistory: [
      {
        version: '2026.1',
        effectiveDate: '2026-03-01',
        updatedDate: '2026-02-18',
        summary: 'Draft revision pending executive sign-off for Spring catalog launch.',
        author: 'Merchandising Team',
      },
    ],
    relatedTicketIds: [],
    isDemo: true,
  },

  // --------------------------------------------------------------------------
  // Document 9: Domestic Standard & Carrier Escalation Guidelines
  // --------------------------------------------------------------------------
  {
    id: 'KB-SHP-01',
    slug: 'shipping-guidelines',
    title: 'Domestic Standard and Carrier Escalation Guidelines',
    category: 'shipping_delivery',
    categoryLabel: 'Shipping & Delivery',
    version: '2025.3',
    status: 'published',
    effectiveDate: '2025-09-01',
    updatedDate: '2026-01-10',
    author: 'Carrier Relations Team',
    summary:
      'Standard shipping tiers, expected transit windows across US domestic zones, carrier escalation matrix, and weather delay handling.',
    tags: ['shipping', 'transit-times', 'fedex', 'usps', 'ups', 'weather-delay'],
    sections: [
      {
        sectionNumber: 'Section 2.1',
        title: 'Standard Transit Day Matrix',
        content:
          'Ground parcels are scheduled for 3 to 5 business day delivery across contiguous US regions. Remote zones and Alaska/Hawaii require 7 to 10 business days.',
      },
      {
        sectionNumber: 'Section 2.2',
        title: 'Severe Weather and Force Majeure Notices',
        content:
          'During active weather disruption declarations issued by major carriers, SLA delivery guarantees are temporarily extended by 48 hours before transit investigation triggers.',
      },
    ],
    versionHistory: [
      {
        version: '2025.3',
        effectiveDate: '2025-09-01',
        updatedDate: '2026-01-10',
        summary: 'Updated carrier holiday schedule and severe storm protocol.',
        author: 'Logistics Operations',
      },
    ],
    relatedTicketIds: [],
    isDemo: true,
  },
];
