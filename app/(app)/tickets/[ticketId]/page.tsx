import type { Metadata } from 'next';
import { notFound } from 'next/navigation';

import { getTicketById } from '@/lib/demo/demo-helpers';
import { DEMO_TICKETS } from '@/lib/demo/ecommerce-fixtures';
import { TicketResolutionWorkspace } from '@/components/tickets';

import {
  isValidTicketUuid,
  resolveTicketRoute,
} from '@/lib/tickets/route-resolution';

interface TicketDetailPageProps {
  params: Promise<{
    ticketId: string;
  }>;
}

export const dynamicParams = true;

export function generateStaticParams() {
  return DEMO_TICKETS.map((ticket) => ({
    ticketId: ticket.id,
  }));
}

export async function generateMetadata({
  params,
}: TicketDetailPageProps): Promise<Metadata> {
  const { ticketId } = await params;
  const demoTicket = getTicketById(ticketId);

  if (demoTicket) {
    return {
      title: `${demoTicket.displayId}: ${demoTicket.subject} — SupportFlow AI`,
      description: `Support ticket ${demoTicket.displayId} — Customer ${demoTicket.customer.name}`,
    };
  }

  if (isValidTicketUuid(ticketId)) {
    return {
      title: 'Ticket Resolution — SupportFlow AI',
      description:
        'AI-assisted customer support resolution workspace for e-commerce operations.',
    };
  }

  return {
    title: 'Ticket Not Found — SupportFlow AI',
    description: 'The requested support ticket could not be found.',
  };
}

export default async function TicketDetailPage({
  params,
}: TicketDetailPageProps) {
  const { ticketId } = await params;
  const demoTicket = getTicketById(ticketId);

  const resolution = resolveTicketRoute(
    ticketId,
    Boolean(demoTicket)
  );

  if (resolution.kind === 'demo' && demoTicket) {
    return (
      <TicketResolutionWorkspace
        mode="demo"
        initialTicketId={demoTicket.id}
        initialTickets={DEMO_TICKETS}
      />
    );
  }

  if (resolution.kind === 'live') {
    return (
      <TicketResolutionWorkspace
        mode="live"
        initialTicketId={resolution.ticketId}
      />
    );
  }

  notFound();
}