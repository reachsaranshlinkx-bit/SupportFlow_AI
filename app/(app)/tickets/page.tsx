import { Metadata } from 'next';
import { TicketResolutionWorkspace } from '@/components/tickets';

export const metadata: Metadata = {
  title: 'Ticket Resolution Workspace — SupportFlow AI',
  description:
    'AI-assisted customer support resolution workspace for e-commerce operations.',
};

export default function TicketsLandingPage() {
  return <TicketResolutionWorkspace mode="live" />;
}
