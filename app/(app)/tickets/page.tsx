import { Metadata } from 'next';
import { TicketResolutionWorkspace } from '@/components/tickets';
import { DEMO_TICKETS } from '@/lib/demo/ecommerce-fixtures';

export const metadata: Metadata = {
  title: 'Ticket Resolution Workspace — SupportFlow AI',
  description:
    'AI-assisted customer support resolution workspace for e-commerce operations.',
};

export default function TicketsLandingPage() {
  const defaultTicket = DEMO_TICKETS[0];

  return (
    <TicketResolutionWorkspace
      initialTicketId={defaultTicket.id}
      initialTickets={DEMO_TICKETS}
    />
  );
}
