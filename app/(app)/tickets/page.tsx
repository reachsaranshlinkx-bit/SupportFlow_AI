import { Metadata } from 'next';
import { TicketResolutionWorkspace } from '@/components/tickets';
import { getValidTicketQueryId } from '@/lib/tickets/route-resolution';

export const metadata: Metadata = {
  title: 'Ticket Resolution Workspace — SupportFlow AI',
  description:
    'AI-assisted customer support resolution workspace for e-commerce operations.',
};

interface TicketsLandingPageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function TicketsLandingPage({
  searchParams,
}: TicketsLandingPageProps) {
  const resolvedSearchParams = await searchParams;
  const rawTicketParam = resolvedSearchParams?.ticket;

  const validTicketUuid = getValidTicketQueryId(rawTicketParam);

  return (
    <TicketResolutionWorkspace
      mode="live"
      initialTicketId={validTicketUuid}
    />
  );
}
