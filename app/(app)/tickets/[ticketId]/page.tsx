import { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { getTicketById } from '@/lib/demo/demo-helpers';
import { DEMO_TICKETS } from '@/lib/demo/ecommerce-fixtures';
import { TicketResolutionWorkspace } from '@/components/tickets';

interface TicketDetailPageProps {
  params: Promise<{
    ticketId: string;
  }>;
}

export function generateStaticParams() {
  return DEMO_TICKETS.map((ticket) => ({
    ticketId: ticket.id,
  }));
}

export async function generateMetadata({
  params,
}: TicketDetailPageProps): Promise<Metadata> {
  const { ticketId } = await params;
  const ticket = getTicketById(ticketId);

  if (!ticket) {
    return {
      title: 'Ticket Not Found — SupportFlow AI',
      description: 'The requested support ticket could not be found.',
    };
  }

  return {
    title: `${ticket.displayId}: ${ticket.subject} — SupportFlow AI`,
    description: `Support ticket ${ticket.displayId} — Customer ${ticket.customer.name}`,
  };
}

export default async function TicketDetailPage({
  params,
}: TicketDetailPageProps) {
  const { ticketId } = await params;
  const ticket = getTicketById(ticketId);

  if (!ticket) {
    notFound();
  }

  return (
    <TicketResolutionWorkspace
      initialTicketId={ticket.id}
      initialTickets={DEMO_TICKETS}
    />
  );
}
