import { Suspense } from 'react';
import { KnowledgeBaseWorkspace } from '@/components/knowledge-base';

function KnowledgeBaseSkeleton() {
  return (
    <div className="space-y-6 animate-pulse p-4">
      <div className="h-10 w-72 bg-muted rounded-md" />
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="h-24 bg-muted rounded-xl" />
        ))}
      </div>
      <div className="h-14 bg-muted rounded-xl" />
      <div className="h-[520px] bg-muted rounded-xl" />
    </div>
  );
}

export default function KnowledgeBasePage() {
  return (
    <Suspense fallback={<KnowledgeBaseSkeleton />}>
      <KnowledgeBaseWorkspace />
    </Suspense>
  );
}
