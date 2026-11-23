import { Metadata } from 'next';
import { ApprovalCenterWorkspace } from '@/components/approvals';

export const metadata: Metadata = {
  title: 'Approval Center — SupportFlow AI',
  description:
    'Three-stage human-in-the-loop review queue for AI-proposed actions, high-value replacements, and policy exceptions.',
};

export default function ApprovalsPage() {
  return <ApprovalCenterWorkspace />;
}
