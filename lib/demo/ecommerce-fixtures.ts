/**
 * SupportFlow AI — Phase 4 M7: Synthetic E-Commerce Fixtures
 *
 * Six realistic, internally consistent support scenarios for e-commerce
 * customer operations. All data is synthetic and deterministic.
 *
 * Monetary values are strictly stored as integer minor units (cents).
 */

import {
  SupportTicketDetail,
  CustomerProfile,
  CustomerOrderSummary,
  DemoFixtureMetadata,
} from './types';

export const DEMO_METADATA: DemoFixtureMetadata = {
  isDemo: true,
  version: '1.0.0',
  scenarioCount: 6,
  generatedDate: '2026-11-20T12:00:00.000Z',
  disclaimer:
    'All entities, orders, tracking numbers, customers, and conversations in this dataset are synthetic fixtures designed for SupportFlow AI interface evaluation. No live transactions or real customer records are contained herein.',
};

// ============================================================================
// Synthetic Customers
// ============================================================================

export const DEMO_CUSTOMERS: Record<string, CustomerProfile> = {
  cust_101: {
    id: 'cust_101',
    name: 'Emily Watson',
    email: 'emily.watson.demo@supportflow.ai',
    avatar: 'EW',
    tier: 'VIP',
    lifetimeOrders: 8,
    lifetimeSpendMinor: 142000, // $1,420.00
    currency: 'USD',
    memberSince: '2024-03-15T00:00:00.000Z',
    phone: '+1 (555) 234-5678',
    notes: 'Long-time customer; prefers email updates over SMS.',
  },
  cust_102: {
    id: 'cust_102',
    name: 'Marcus Vance',
    email: 'marcus.vance.demo@supportflow.ai',
    avatar: 'MV',
    tier: 'Standard',
    lifetimeOrders: 3,
    lifetimeSpendMinor: 62000, // $620.00
    currency: 'USD',
    memberSince: '2025-01-10T00:00:00.000Z',
    phone: '+1 (555) 876-5432',
    notes: 'Coffee enthusiast; frequent kitchen gear purchaser.',
  },
  cust_103: {
    id: 'cust_103',
    name: 'Sophia Chen',
    email: 'sophia.chen.demo@supportflow.ai',
    avatar: 'SC',
    tier: 'Standard',
    lifetimeOrders: 4,
    lifetimeSpendMinor: 48500, // $485.00
    currency: 'USD',
    memberSince: '2024-08-22T00:00:00.000Z',
    phone: '+1 (555) 345-6789',
    notes: 'Outdoor footwear buyer.',
  },
  cust_104: {
    id: 'cust_104',
    name: 'David Miller',
    email: 'david.miller.demo@supportflow.ai',
    avatar: 'DM',
    tier: 'VIP',
    lifetimeOrders: 14,
    lifetimeSpendMinor: 78000, // $780.00
    currency: 'USD',
    memberSince: '2023-11-04T00:00:00.000Z',
    phone: '+1 (555) 456-7890',
    notes: 'Monthly coffee bean recurring subscriber.',
  },
  cust_105: {
    id: 'cust_105',
    name: 'Elena Rostova',
    email: 'elena.rostova.demo@supportflow.ai',
    avatar: 'ER',
    tier: 'Standard',
    lifetimeOrders: 2,
    lifetimeSpendMinor: 19500, // $195.00
    currency: 'USD',
    memberSince: '2025-09-18T00:00:00.000Z',
    phone: '+1 (555) 567-8901',
    notes: 'New buyer; artisan homeware interest.',
  },
  cust_106: {
    id: 'cust_106',
    name: 'James Wilson',
    email: 'james.wilson.demo@supportflow.ai',
    avatar: 'JW',
    tier: 'VIP',
    lifetimeOrders: 6,
    lifetimeSpendMinor: 96000, // $960.00
    currency: 'USD',
    memberSince: '2024-05-30T00:00:00.000Z',
    phone: '+1 (555) 678-9012',
    notes: 'High-end audio equipment customer.',
  },
};

// ============================================================================
// Synthetic Orders
// ============================================================================

export const DEMO_ORDERS: Record<string, CustomerOrderSummary> = {
  'ORD-89211': {
    orderId: 'ord_89211',
    orderNumber: 'ORD-89211',
    orderDate: '2026-11-16T14:22:00.000Z',
    deliveredDate: '2026-11-19T11:45:00.000Z',
    currency: 'USD',
    totalMinor: 14800, // $148.00
    status: 'delivered',
    trackingNumber: 'FX-789214002911',
    carrier: 'FedEx',
    shippingAddress: {
      name: 'Emily Watson',
      street: '742 Evergreen Terrace',
      city: 'Seattle',
      state: 'WA',
      postalCode: '98101',
      country: 'US',
    },
    items: [
      {
        sku: 'SWT-CASH-OAT-M',
        title: '100% Mongolian Cashmere Crewneck Sweater',
        variant: 'Oatmeal / Medium',
        quantity: 1,
        unitPriceMinor: 14800,
        returnEligible: true,
      },
    ],
  },
  'ORD-89104': {
    orderId: 'ord_89104',
    orderNumber: 'ORD-89104',
    orderDate: '2026-11-09T09:15:00.000Z',
    deliveredDate: undefined,
    currency: 'USD',
    totalMinor: 24900, // $249.00
    status: 'shipped',
    trackingNumber: '1Z9999999999999999',
    carrier: 'UPS',
    shippingAddress: {
      name: 'Marcus Vance',
      street: '415 Mission Street, Apt 12B',
      city: 'San Francisco',
      state: 'CA',
      postalCode: '94105',
      country: 'US',
    },
    items: [
      {
        sku: 'APP-ESP-PRO-BLK',
        title: 'Artisan Pro Compact Espresso Machine',
        variant: 'Matte Black / 15-Bar Pump',
        quantity: 1,
        unitPriceMinor: 24900,
        returnEligible: true,
      },
    ],
  },
  'ORD-88942': {
    orderId: 'ord_88942',
    orderNumber: 'ORD-88942',
    orderDate: '2026-11-02T16:40:00.000Z',
    deliveredDate: '2026-11-08T14:10:00.000Z',
    currency: 'USD',
    totalMinor: 13500, // $135.00
    status: 'delivered',
    trackingNumber: '9400111899562340112349',
    carrier: 'USPS',
    shippingAddress: {
      name: 'Sophia Chen',
      street: '1200 Beacon Street',
      city: 'Brookline',
      state: 'MA',
      postalCode: '02446',
      country: 'US',
    },
    items: [
      {
        sku: 'FTW-BOOT-80-TAN',
        title: 'Waterproof All-Weather Trail Boots',
        variant: 'Desert Tan / US Men 8.0',
        quantity: 1,
        unitPriceMinor: 13500,
        returnEligible: true,
      },
    ],
  },
  'ORD-89301': {
    orderId: 'ord_89301',
    orderNumber: 'ORD-89301',
    orderDate: '2026-11-19T08:12:00.000Z',
    deliveredDate: undefined,
    currency: 'USD',
    totalMinor: 4200, // $42.00
    status: 'processing',
    trackingNumber: '9400111899562340998877',
    carrier: 'USPS',
    shippingAddress: {
      name: 'David Miller',
      street: '88 Pine Street, Suite 400',
      city: 'New York',
      state: 'NY',
      postalCode: '10005',
      country: 'US',
    },
    items: [
      {
        sku: 'BEV-COF-ETH-2LB',
        title: 'Single-Origin Ethiopian Yirgacheffe Beans',
        variant: '2 lb Bag / Whole Bean',
        quantity: 1,
        unitPriceMinor: 4200,
        returnEligible: false,
      },
    ],
  },
  'ORD-89350': {
    orderId: 'ord_89350',
    orderNumber: 'ORD-89350',
    orderDate: '2026-11-20T11:25:00.000Z',
    deliveredDate: undefined,
    currency: 'USD',
    totalMinor: 8900, // $89.00
    status: 'unfulfilled',
    trackingNumber: 'PENDING_GENERATION',
    carrier: 'FedEx',
    shippingAddress: {
      name: 'Elena Rostova',
      street: '350 Fifth Avenue',
      city: 'New York',
      state: 'NY',
      postalCode: '10118',
      country: 'US',
    },
    items: [
      {
        sku: 'KIT-POUR-SET-WHT',
        title: 'Ceramic Pour-Over Coffee Dripper + Glass Carafe Set',
        variant: 'Matte White Ceramic',
        quantity: 1,
        unitPriceMinor: 8900,
        returnEligible: true,
      },
    ],
  },
  'ORD-86102': {
    orderId: 'ord_86102',
    orderNumber: 'ORD-86102',
    orderDate: '2026-07-21T11:05:00.000Z',
    deliveredDate: '2026-07-25T15:30:00.000Z',
    currency: 'USD',
    totalMinor: 19900, // $199.00
    status: 'delivered',
    trackingNumber: '1Z8888888888888888',
    carrier: 'UPS',
    shippingAddress: {
      name: 'James Wilson',
      street: '1600 Amphitheatre Parkway',
      city: 'Mountain View',
      state: 'CA',
      postalCode: '94043',
      country: 'US',
    },
    items: [
      {
        sku: 'AUD-HPH-PRO-GRY',
        title: 'Noise-Cancelling Wireless Studio Headphones',
        variant: 'Space Gray / Active NC',
        quantity: 1,
        unitPriceMinor: 19900,
        returnEligible: false, // Past 30d return window, but within 1-year warranty
      },
    ],
  },
};

// ============================================================================
// Six Synthetic Support Scenarios
// ============================================================================

export const DEMO_TICKETS: SupportTicketDetail[] = [
  // --------------------------------------------------------------------------
  // Scenario 1: Damaged Cashmere Sweater
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1042',
    displayId: 'TKT-1042',
    subject: 'Torn collar seam on cashmere sweater delivered yesterday',
    status: 'open',
    priority: 'high',
    category: 'damaged_item',
    channel: 'email',
    customer: DEMO_CUSTOMERS['cust_101'],
    order: DEMO_ORDERS['ORD-89211'],
    assignedAgent: 'Alex Rivera',
    createdAt: '2026-11-20T08:32:00.000Z',
    updatedAt: '2026-11-20T09:14:00.000Z',
    slaDeadline: '2026-11-20T12:32:00.000Z',
    slaRemainingMinutes: 48,
    messages: [
      {
        id: 'msg_1042_1',
        ticketId: 'tkt_1042',
        authorType: 'customer',
        authorName: 'Emily Watson',
        authorAvatar: 'EW',
        visibility: 'public',
        content:
          "Hi Support Team, I received my order #ORD-89211 yesterday afternoon. When I opened the package and tried on the Oatmeal Cashmere Crewneck, I noticed a 2-inch unraveling seam along the left side of the collar ribbing. I was really looking forward to wearing this for an event this weekend. I've attached a photo showing the tear. Could you please send a replacement right away?",
        timestamp: '2026-11-20T08:32:00.000Z',
        attachments: [
          {
            id: 'att_1042_photo',
            name: 'collar_seam_tear.jpg',
            sizeBytes: 1845200,
            mimeType: 'image/jpeg',
            previewUrl: '/placeholder-damage-collar.jpg',
          },
        ],
      },
      {
        id: 'msg_1042_2',
        ticketId: 'tkt_1042',
        authorType: 'agent',
        authorName: 'Alex Rivera',
        authorAvatar: 'AR',
        visibility: 'internal',
        content:
          'Internal note: Verified customer is VIP with 8 past orders and 0 prior return claims. FedEx tracking confirms delivered yesterday at 11:45 AM. Photo confirms factory stitching defect. Stock check shows 4 units remaining of Oatmeal Size M in warehouse.',
        timestamp: '2026-11-20T09:14:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'damaged_item',
      confidenceScore: 0.96,
      urgency: 'high',
      sentiment: 'frustrated',
      suggestedDraftReply:
        "Dear Emily,\n\nThank you for reaching out and sharing the photo of your Cashmere Crewneck. I am so sorry that your sweater arrived with a damaged collar seam—this certainly falls short of our craftsmanship standards, especially ahead of your weekend plans.\n\nI have pre-approved an immediate, complimentary replacement in Oatmeal / Size M with expedited 2-day delivery. Because the item arrived damaged, you do not need to trouble yourself with returning the defective sweater. You may dispose of or recycle it as you see fit.\n\nYour replacement order number is #ORD-89211-R1 and tracking will follow shortly. Please accept our sincere apologies for the inconvenience!\n\nWarm regards,\nAlex Rivera\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-POL-03',
          articleTitle: 'Damaged and Defective Goods Policy',
          section: 'Section 3.2: Immediate Replacement for In-Transit Damage',
          version: '2026.1',
          relevanceScore: 0.98,
          excerpt:
            'If an item arrives with manufacturing defects or shipping damage verified by photographic evidence within 48 hours of delivery, SupportFlow authorizes immediate replacement without requiring physical return of the damaged unit.',
          citationUrl: '/knowledge-base/damaged-goods',
        },
        {
          articleId: 'KB-VIP-01',
          articleTitle: 'VIP Tier Customer Courtesy Guidelines',
          section: 'Section 1.4: Expedited Courier Upgrades',
          version: '2025.4',
          relevanceScore: 0.94,
          excerpt:
            'VIP tier customers experiencing defective item arrivals are eligible for automatic courier priority upgrade to 2-Day Air at no additional charge.',
          citationUrl: '/knowledge-base/vip-courtesy',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1042_1',
          toolName: 'store_order_lookup',
          status: 'success',
          durationMs: 210,
          invokedAt: '2026-11-20T08:32:05.000Z',
          inputSummary: 'orderId: "ORD-89211", customerId: "cust_101"',
          outputSummary:
            'Order found. Status: delivered. Item: SWT-CASH-OAT-M ($148.00). Return eligible: true.',
        },
        {
          id: 'trace_1042_2',
          toolName: 'carrier_tracking_verify',
          status: 'success',
          durationMs: 180,
          invokedAt: '2026-11-20T08:32:06.000Z',
          inputSummary: 'carrier: "FedEx", trackingNumber: "FX-789214002911"',
          outputSummary:
            'Delivery confirmed 2026-11-19 11:45 AM. Left at front porch. Signature: not required.',
        },
        {
          id: 'trace_1042_3',
          toolName: 'warehouse_inventory_check',
          status: 'success',
          durationMs: 145,
          invokedAt: '2026-11-20T08:32:07.000Z',
          inputSummary: 'sku: "SWT-CASH-OAT-M", location: "WH-WEST-1"',
          outputSummary: 'In stock: 4 units available for immediate pick.',
        },
        {
          id: 'trace_1042_4',
          toolName: 'refund_eligibility_calc',
          status: 'success',
          durationMs: 45,
          invokedAt: '2026-11-20T08:32:08.000Z',
          inputSummary: 'actionType: "replacement", totalMinor: 14800',
          outputSummary:
            'Eligibility passed. Note: Amount ($148.00) exceeds $100.00 autonomous threshold; requires supervisor sign-off.',
        },
      ],
      proposedAction: {
        id: 'act_1042_rep',
        ticketId: 'tkt_1042',
        type: 'replacement',
        amountMinor: 14800,
        currency: 'USD',
        status: 'pending_approval',
        rationale:
          'Customer reported and verified collar damage within 24h of delivery. Total replacement value $148.00 exceeds standard $100.00 auto-dispatch limit, routing to supervisor review.',
        requiresSupervisorApproval: true,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Damaged Arrival Policy §3.2 & Value Threshold Rule',
          details:
            'Photo verified. Delivered < 48 hours ago. Order value $148.00 requires supervisor approval per financial safety policy.',
          evaluatedAt: '2026-11-20T08:32:08.000Z',
        },
      },
    },
  },

  // --------------------------------------------------------------------------
  // Scenario 2: Lost Espresso Machine in Transit
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1041',
    displayId: 'TKT-1041',
    subject: "Espresso machine package tracking hasn't updated in 5 days",
    status: 'pending',
    priority: 'urgent',
    category: 'delivery_delay',
    channel: 'chat',
    customer: DEMO_CUSTOMERS['cust_102'],
    order: DEMO_ORDERS['ORD-89104'],
    assignedAgent: 'David Müller',
    createdAt: '2026-11-20T07:15:00.000Z',
    updatedAt: '2026-11-20T08:00:00.000Z',
    slaDeadline: '2026-11-20T10:15:00.000Z',
    slaRemainingMinutes: 18,
    messages: [
      {
        id: 'msg_1041_1',
        ticketId: 'tkt_1041',
        authorType: 'customer',
        authorName: 'Marcus Vance',
        authorAvatar: 'MV',
        visibility: 'public',
        content:
          'Hello, I ordered an Artisan Pro Espresso Machine (#ORD-89104) on Nov 9. The estimated delivery was Nov 14. UPS tracking has been stuck at "Departed Sort Facility - Hodgkins, IL" since Nov 15 with no new scans. It is now 5 days past due and customer support at UPS told me only the sender can initiate a tracer.',
        timestamp: '2026-11-20T07:15:00.000Z',
      },
      {
        id: 'msg_1041_2',
        ticketId: 'tkt_1041',
        authorType: 'agent',
        authorName: 'David Müller',
        authorAvatar: 'DM',
        visibility: 'internal',
        content:
          'Carrier scan stalled > 96 hours. Submitted carrier investigation tracer ticket with UPS Account Desk under #UPS-TRC-99214. Stalling replacement dispatch pending 24h carrier ping.',
        timestamp: '2026-11-20T08:00:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'delivery_delay',
      confidenceScore: 0.94,
      urgency: 'urgent',
      sentiment: 'frustrated',
      suggestedDraftReply:
        "Hello Marcus,\n\nThank you for bringing this to our attention. I completely understand your frustration—waiting on an espresso machine that is 5 days overdue is definitely not the experience we want for you.\n\nI just checked the carrier telemetry and confirmed that tracking hasn't updated since November 15. We have opened an official carrier trace (#UPS-TRC-99214) with UPS Freight Support.\n\nUnder our Lost in Transit Guarantee, if UPS does not provide a confirmed delivery update within 24 hours (by tomorrow morning at 10:00 AM PST), we will immediately release a brand-new replacement unit with Next-Day Air priority, or issue a full refund of $249.00 if you prefer.\n\nI will personally monitor your case and reach back out the moment UPS responds.\n\nBest regards,\nDavid Müller\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-SHP-02',
          articleTitle: 'Lost in Transit Resolution Protocol',
          section: 'Section 4.1: Carrier Scan Stall Thresholds',
          version: '2026.1',
          relevanceScore: 0.95,
          excerpt:
            'When carrier tracking displays no scanning activity for 96 consecutive hours beyond the estimated delivery date, SupportFlow files an automated carrier trace and authorizes immediate reshipment or refund after a 24-hour verification window.',
          citationUrl: '/knowledge-base/lost-in-transit',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1041_1',
          toolName: 'carrier_tracking_verify',
          status: 'success',
          durationMs: 240,
          invokedAt: '2026-11-20T07:15:04.000Z',
          inputSummary: 'carrier: "UPS", trackingNumber: "1Z9999999999999999"',
          outputSummary:
            'Last scan: 2026-11-15 03:12:00 UTC at Hodgkins IL Hub. Current status: In Transit (Delayed).',
        },
        {
          id: 'trace_1041_2',
          toolName: 'courier_status_ping',
          status: 'success',
          durationMs: 315,
          invokedAt: '2026-11-20T07:15:06.000Z',
          inputSummary: 'action: "file_tracer", trackingNumber: "1Z9999999999999999"',
          outputSummary: 'Tracer created. Reference: UPS-TRC-99214. SLA: 24h.',
        },
      ],
      proposedAction: {
        id: 'act_1041_esc',
        ticketId: 'tkt_1041',
        type: 'replacement',
        amountMinor: 24900,
        currency: 'USD',
        status: 'pending_approval',
        rationale:
          'Shipment stalled > 96 hours past estimated delivery. High-value appliance ($249.00). Propose replacement shipment release once 24h tracer window expires.',
        requiresSupervisorApproval: true,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Lost in Transit Policy §4.1',
          details:
            'Order shipped 11 days ago; zero tracking updates for 120 hours. Eligible for replacement subject to tracer confirmation.',
          evaluatedAt: '2026-11-20T07:15:06.000Z',
        },
      },
    },
  },

  // --------------------------------------------------------------------------
  // Scenario 3: Wrong Size Boot Return & Exchange
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1040',
    displayId: 'TKT-1040',
    subject: 'Need to exchange trail boots for size 8.5',
    status: 'open',
    priority: 'normal',
    category: 'return_refund',
    channel: 'web',
    customer: DEMO_CUSTOMERS['cust_103'],
    order: DEMO_ORDERS['ORD-88942'],
    assignedAgent: 'Alex Rivera',
    createdAt: '2026-11-20T06:10:00.000Z',
    updatedAt: '2026-11-20T06:45:00.000Z',
    slaDeadline: '2026-11-20T14:10:00.000Z',
    slaRemainingMinutes: 215,
    messages: [
      {
        id: 'msg_1040_1',
        ticketId: 'tkt_1040',
        authorType: 'customer',
        authorName: 'Sophia Chen',
        authorAvatar: 'SC',
        visibility: 'public',
        content:
          "Hi, I received my All-Weather Trail Boots from order #ORD-88942 last week. They are fantastic quality, but size 8.0 is a half-size too small in the toe box with hiking socks. Can I exchange them for size 8.5 in the same Desert Tan color? The boots are unworn with original tags still attached in the shoe box.",
        timestamp: '2026-11-20T06:10:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'return_refund',
      confidenceScore: 0.98,
      urgency: 'normal',
      sentiment: 'neutral',
      suggestedDraftReply:
        "Hi Sophia,\n\nThanks for reaching out! We're glad you love the quality of the Trail Boots, and we'd be delighted to help you get the right fit for your hikes.\n\nI checked our inventory, and we have size 8.5 in Desert Tan in stock. I have generated a prepaid USPS return shipping label for your size 8.0 boots, which you can download from the link below:\n\n[Download Prepaid USPS Return Label](#)\n\nAs soon as USPS scans the return package, our system will automatically release your replacement size 8.5 boots without waiting for the package to arrive back at our warehouse. You have 18 days remaining in your 30-day return window.\n\nPlease let us know if you need any other assistance!\n\nBest,\nAlex Rivera\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-RET-01',
          articleTitle: '30-Day Return and Size Exchange Policy',
          section: 'Section 2.1: Apparel and Footwear Exchanges',
          version: '2026.1',
          relevanceScore: 0.99,
          excerpt:
            'Customers may exchange unworn footwear with original packaging within 30 days of delivery. SupportFlow provides free return shipping labels for all domestic size exchanges.',
          citationUrl: '/knowledge-base/returns-exchanges',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1040_1',
          toolName: 'store_order_lookup',
          status: 'success',
          durationMs: 165,
          invokedAt: '2026-11-20T06:10:03.000Z',
          inputSummary: 'orderNumber: "ORD-88942"',
          outputSummary:
            'Order found. Delivered 2026-11-08 (12 days ago). 18 days remaining in return window. Return eligible: true.',
        },
        {
          id: 'trace_1040_2',
          toolName: 'warehouse_inventory_check',
          status: 'success',
          durationMs: 140,
          invokedAt: '2026-11-20T06:10:04.000Z',
          inputSummary: 'sku: "FTW-BOOT-85-TAN"',
          outputSummary: 'In stock: 14 units available in Warehouse East.',
        },
      ],
      proposedAction: {
        id: 'act_1040_label',
        ticketId: 'tkt_1040',
        type: 'return_label',
        amountMinor: 0,
        currency: 'USD',
        status: 'draft',
        rationale:
          'Eligible size exchange within 30-day window. Generated free USPS return label; exchange unit size 8.5 placed on hold.',
        requiresSupervisorApproval: false,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Standard Size Exchange Eligibility',
          details:
            'Order delivered 12 days ago (< 30 days). Target SKU in stock. Autonomous resolution permitted.',
          evaluatedAt: '2026-11-20T06:10:04.000Z',
        },
      },
    },
  },

  // --------------------------------------------------------------------------
  // Scenario 4: Duplicate Coffee Subscription Charge
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1039',
    displayId: 'TKT-1039',
    subject: 'Duplicate charge on credit card statement for coffee order',
    status: 'open',
    priority: 'high',
    category: 'billing_issue',
    channel: 'email',
    customer: DEMO_CUSTOMERS['cust_104'],
    order: DEMO_ORDERS['ORD-89301'],
    assignedAgent: 'Alex Rivera',
    createdAt: '2026-11-20T08:15:00.000Z',
    updatedAt: '2026-11-20T08:40:00.000Z',
    slaDeadline: '2026-11-20T12:15:00.000Z',
    slaRemainingMinutes: 72,
    messages: [
      {
        id: 'msg_1039_1',
        ticketId: 'tkt_1039',
        authorType: 'customer',
        authorName: 'David Miller',
        authorAvatar: 'DM',
        visibility: 'public',
        content:
          'Hi team, I placed order #ORD-89301 yesterday morning for my usual 2 lb bag of Ethiopian Yirgacheffe. During checkout the page spun for about 20 seconds, and when I looked at my card statement today I see two identical charges of $42.00 at 8:12 AM. Can someone please void the second transaction?',
        timestamp: '2026-11-20T08:15:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'billing_issue',
      confidenceScore: 0.97,
      urgency: 'high',
      sentiment: 'frustrated',
      suggestedDraftReply:
        "Hi David,\n\nThank you for alerting us right away. I pulled up your payment audit logs and confirmed that a transient network timeout during checkout caused duplicate authorizations (ref: ch_1N48a and ch_1N48b) for your order #ORD-89301.\n\nI have immediately voided the second $42.00 charge. Because this was caught within 24 hours while the transaction was still in a pending authorization state, the pending hold should disappear from your online banking statement within 1–2 business days with no overdraft or statement balance impact.\n\nYour coffee order is roasting as scheduled and tracking will be sent later today. We truly appreciate your VIP loyalty and apologize for the checkout hiccup!\n\nBest regards,\nAlex Rivera\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-BIL-01',
          articleTitle: 'Payment Gateway and Duplicate Billing Protocols',
          section: 'Section 1.2: Immediate Void for Idempotency Collision',
          version: '2025.3',
          relevanceScore: 0.99,
          excerpt:
            'When two identical charges occur within a 60-second window on a single user checkout session, customer support agents are authorized to immediately void the redundant charge without manager escalation.',
          citationUrl: '/knowledge-base/duplicate-billing',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1039_1',
          toolName: 'payment_gateway_audit',
          status: 'success',
          durationMs: 280,
          invokedAt: '2026-11-20T08:15:04.000Z',
          inputSummary: 'customerId: "cust_104", amountMinor: 4200, windowSec: 60',
          outputSummary:
            'Duplicate charges confirmed: ch_1N48a ($42.00 captured), ch_1N48b ($42.00 authorized). Same timestamp.',
        },
        {
          id: 'trace_1039_2',
          toolName: 'refund_eligibility_calc',
          status: 'success',
          durationMs: 40,
          invokedAt: '2026-11-20T08:15:05.000Z',
          inputSummary: 'chargeId: "ch_1N48b", reason: "duplicate_charge"',
          outputSummary:
            'Eligible for immediate automated void. Supervisor approval not required.',
        },
      ],
      proposedAction: {
        id: 'act_1039_void',
        ticketId: 'tkt_1039',
        type: 'refund',
        amountMinor: 4200,
        currency: 'USD',
        status: 'draft',
        rationale:
          'Verified checkout timeout idempotency collision. Two $42.00 charges against single bag of beans. Ready to execute void.',
        requiresSupervisorApproval: false,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Duplicate Charge Remediation Policy §1.2',
          details:
            'Twin charges verified via payment gateway logs. Single order fulfillment. Auto-approved.',
          evaluatedAt: '2026-11-20T08:15:05.000Z',
        },
      },
    },
  },

  // --------------------------------------------------------------------------
  // Scenario 5: Pre-Dispatch Order Cancellation
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1038',
    displayId: 'TKT-1038',
    subject: 'Please cancel order #ORD-89350 placed 30 mins ago',
    status: 'open',
    priority: 'normal',
    category: 'order_cancellation',
    channel: 'chat',
    customer: DEMO_CUSTOMERS['cust_105'],
    order: DEMO_ORDERS['ORD-89350'],
    assignedAgent: 'David Müller',
    createdAt: '2026-11-20T11:55:00.000Z',
    updatedAt: '2026-11-20T12:00:00.000Z',
    slaDeadline: '2026-11-20T15:55:00.000Z',
    slaRemainingMinutes: 180,
    messages: [
      {
        id: 'msg_1038_1',
        ticketId: 'tkt_1038',
        authorType: 'customer',
        authorName: 'Elena Rostova',
        authorAvatar: 'ER',
        visibility: 'public',
        content:
          'Hi, I just submitted order #ORD-89350 about 30 minutes ago for the Ceramic Pour-Over Set. I realized my partner had already purchased the exact same set for my birthday. Could you please cancel this order and refund my card before it gets shipped out?',
        timestamp: '2026-11-20T11:55:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'order_cancellation',
      confidenceScore: 0.99,
      urgency: 'normal',
      sentiment: 'neutral',
      suggestedDraftReply:
        "Hello Elena,\n\nNo problem at all! I have checked your order #ORD-89350 and caught it in time before our warehouse began packing it.\n\nI have successfully cancelled the order and initiated a full refund of $89.00 back to your original payment method. Depending on your financial institution, you will see the funds credited within 3–5 business days.\n\nHappy early birthday, and we hope you enjoy the pour-over set your partner picked out for you!\n\nBest,\nDavid Müller\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-CAN-01',
          articleTitle: 'Order Cancellation Windows and Procedures',
          section: 'Section 1.1: Pre-Fulfillment Cancellation Guarantee',
          version: '2026.1',
          relevanceScore: 0.99,
          excerpt:
            'Orders in unfulfilled status submitted within 60 minutes of request are eligible for instant cancellation and full refund without restocking fees.',
          citationUrl: '/knowledge-base/order-cancellation',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1038_1',
          toolName: 'warehouse_fulfillment_check',
          status: 'success',
          durationMs: 190,
          invokedAt: '2026-11-20T11:55:03.000Z',
          inputSummary: 'orderNumber: "ORD-89350"',
          outputSummary:
            'Status: unfulfilled. Pick list not yet generated. Cancellation lock acquired successfully.',
        },
      ],
      proposedAction: {
        id: 'act_1038_cancel',
        ticketId: 'tkt_1038',
        type: 'cancel_order',
        amountMinor: 8900,
        currency: 'USD',
        status: 'draft',
        rationale:
          'Order placed 30 mins ago; warehouse status is unfulfilled. Eligible for instant cancellation and $89.00 refund.',
        requiresSupervisorApproval: false,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Pre-Shipment Cancellation Guarantee §1.1',
          details:
            'Order age: 30 minutes (< 60m threshold). Fulfillment status: unfulfilled. Auto-cancellation approved.',
          evaluatedAt: '2026-11-20T11:55:04.000Z',
        },
      },
    },
  },

  // --------------------------------------------------------------------------
  // Scenario 6: Headphone Warranty Claim
  // --------------------------------------------------------------------------
  {
    id: 'tkt_1037',
    displayId: 'TKT-1037',
    subject: 'Studio headphones left ear cup not holding charge (4 months old)',
    status: 'pending',
    priority: 'normal',
    category: 'warranty_claim',
    channel: 'email',
    customer: DEMO_CUSTOMERS['cust_106'],
    order: DEMO_ORDERS['ORD-86102'],
    assignedAgent: 'Alex Rivera',
    createdAt: '2026-11-20T05:20:00.000Z',
    updatedAt: '2026-11-20T06:15:00.000Z',
    slaDeadline: '2026-11-20T13:20:00.000Z',
    slaRemainingMinutes: 145,
    messages: [
      {
        id: 'msg_1037_1',
        ticketId: 'tkt_1037',
        authorType: 'customer',
        authorName: 'James Wilson',
        authorAvatar: 'JW',
        visibility: 'public',
        content:
          "Hello, I purchased the Noise-Cancelling Studio Headphones (#ORD-86102) in late July. They worked great until last week when the left ear cup began dying after 15 minutes of use, while the right ear cup still holds an 8-hour charge. I tried multiple USB-C cables and performed a hard factory reset twice with no improvement. Is this covered under the 1-year warranty?",
        timestamp: '2026-11-20T05:20:00.000Z',
      },
      {
        id: 'msg_1037_2',
        ticketId: 'tkt_1037',
        authorType: 'agent',
        authorName: 'Alex Rivera',
        authorAvatar: 'AR',
        visibility: 'internal',
        content:
          'Serial number check: Verified audio unit within 1-Year Limited Warranty (day 122 of 365). Customer performed required troubleshooting steps. RMA replacement unit requires supervisor approval because unit value is $199.00.',
        timestamp: '2026-11-20T06:15:00.000Z',
      },
    ],
    aiInvestigation: {
      intent: 'warranty_claim',
      confidenceScore: 0.95,
      urgency: 'normal',
      sentiment: 'neutral',
      suggestedDraftReply:
        "Hello James,\n\nThank you for reaching out, and thank you for taking the time to test with multiple cables and perform the factory reset.\n\nI verified your purchase of the Studio Headphones (#ORD-86102) on July 21. You are well within our 1-Year Limited Hardware Warranty (which runs through July 2027). The battery cell degradation in the left ear cup clearly qualifies for an official warranty replacement.\n\nI have submitted a warranty RMA authorization request for a brand-new replacement unit ($199.00 value). As soon as our supervisor approves the warranty intake (typically within 1–2 hours), we will email you a prepaid return shipping box so you can send the defective pair to our audio repair center.\n\nWe appreciate your patience while we get this sorted out for you!\n\nBest regards,\nAlex Rivera\nSupportFlow Operations",
      citations: [
        {
          articleId: 'KB-WAR-01',
          articleTitle: '1-Year Limited Hardware Warranty Terms',
          section: 'Section 5.2: Internal Battery Degradation',
          version: '2025.2',
          relevanceScore: 0.97,
          excerpt:
            'SupportFlow covers battery capacity retention below 50% within 12 months of purchase date, provided normal usage guidelines have been followed.',
          citationUrl: '/knowledge-base/hardware-warranty',
        },
      ],
      toolTraces: [
        {
          id: 'trace_1037_1',
          toolName: 'order_warranty_lookup',
          status: 'success',
          durationMs: 215,
          invokedAt: '2026-11-20T05:20:04.000Z',
          inputSummary: 'orderNumber: "ORD-86102", sku: "AUD-HPH-PRO-GRY"',
          outputSummary:
            'Purchase date: 2026-07-21. Days elapsed: 122. Coverage status: Active (243 days remaining).',
        },
        {
          id: 'trace_1037_2',
          toolName: 'troubleshooting_evaluation',
          status: 'success',
          durationMs: 110,
          invokedAt: '2026-11-20T05:20:05.000Z',
          inputSummary: 'diagnosticSteps: ["cable_swap", "factory_reset"]',
          outputSummary:
            'Standard troubleshooting complete. Hardware RMA replacement warranted.',
        },
      ],
      proposedAction: {
        id: 'act_1037_warranty',
        ticketId: 'tkt_1037',
        type: 'replacement',
        amountMinor: 19900,
        currency: 'USD',
        status: 'pending_approval',
        rationale:
          '1-year hardware warranty claim. Battery degradation in left ear cup. Unit value $199.00 exceeds $150.00 warranty threshold; routing for supervisor sign-off.',
        requiresSupervisorApproval: true,
        eligibilityCheck: {
          passed: true,
          ruleName: 'Limited Hardware Warranty §5.2',
          details:
            'Order age 122 days (< 365 days). Diagnostic criteria fulfilled. Warranty replacement approved pending supervisor review.',
          evaluatedAt: '2026-11-20T05:20:05.000Z',
        },
      },
    },
  },
];
