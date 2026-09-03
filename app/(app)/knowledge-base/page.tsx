'use client';

import { useState } from 'react';
import {
  Search,
  Plus,
  BookOpen,
  Eye,
  ThumbsUp,
  FileText,
  TrendingUp,
  Filter,
} from 'lucide-react';

import { PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Separator } from '@/components/ui/separator';
import { StatCard } from '@/components/layout/stat-card';
import { StatusPill, statusTone } from '@/components/layout/status-pill';
import { knowledgeArticles } from '@/lib/mock-data';

const categories = ['All', 'Integrations', 'Configuration', 'Security', 'API', 'Automation', 'Data Management', 'Migration'];

export default function KnowledgeBasePage() {
  const [query, setQuery] = useState('');
  const [activeCat, setActiveCat] = useState('All');

  const filtered = knowledgeArticles.filter(
    (a) =>
      (activeCat === 'All' || a.category === activeCat) &&
      a.title.toLowerCase().includes(query.toLowerCase())
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Knowledge Base"
        description="Centralized articles your AI uses to answer customers"
      >
        <Button variant="outline" size="sm">
          <Filter className="mr-2 h-4 w-4" />
          Filter
        </Button>
        <Button size="sm">
          <Plus className="mr-2 h-4 w-4" />
          New Article
        </Button>
      </PageHeader>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard label="Total Articles" value="147" delta="6 new" deltaType="up" icon={BookOpen} iconColor="text-primary" />
        <StatCard label="Total Views" value="82.4k" delta="14%" deltaType="up" icon={Eye} iconColor="text-info" />
        <StatCard label="Avg Helpfulness" value="91%" delta="2%" deltaType="up" icon={ThumbsUp} iconColor="text-success" />
      </div>

      {/* Search + categories */}
      <div className="space-y-4">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search articles by title, tag, or author..."
            className="h-11 pl-9"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          {categories.map((cat) => (
            <button
              key={cat}
              onClick={() => setActiveCat(cat)}
              className={`rounded-full border px-3 py-1.5 text-xs font-medium transition-all ${
                activeCat === cat
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-border bg-card text-muted-foreground hover:bg-accent'
              }`}
            >
              {cat}
            </button>
          ))}
        </div>
      </div>

      {/* Articles grid */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        {filtered.map((a) => (
          <Card
            key={a.id}
            className="group cursor-pointer transition-all duration-200 hover:shadow-md hover:-translate-y-0.5"
          >
            <CardContent className="p-5">
              <div className="flex items-start justify-between">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <FileText className="h-[18px] w-[18px]" />
                </div>
                <StatusPill tone={statusTone(a.status)} dot>
                  {a.status}
                </StatusPill>
              </div>
              <h3 className="mt-3 line-clamp-2 text-sm font-medium leading-snug group-hover:text-primary">
                {a.title}
              </h3>
              <p className="mt-1 text-xs text-muted-foreground">
                {a.id} · {a.category}
              </p>
              <Separator className="my-4" />
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Avatar className="h-6 w-6">
                    <AvatarFallback className="bg-muted text-[10px] font-medium">
                      {a.author.split(' ').map((n) => n[0]).join('')}
                    </AvatarFallback>
                  </Avatar>
                  <span className="text-xs text-muted-foreground">{a.author}</span>
                </div>
                <span className="text-xs text-muted-foreground">{a.updatedAt}</span>
              </div>
              <div className="mt-3 flex items-center gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1">
                  <Eye className="h-3.5 w-3.5" />
                  {a.views.toLocaleString()}
                </span>
                <span className="flex items-center gap-1">
                  <ThumbsUp className="h-3.5 w-3.5" />
                  {a.helpful}%
                </span>
                <span className="flex items-center gap-1 ml-auto text-success">
                  <TrendingUp className="h-3.5 w-3.5" />
                </span>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {filtered.length === 0 && (
        <div className="rounded-xl border border-dashed py-16 text-center">
          <BookOpen className="mx-auto h-8 w-8 text-muted-foreground" />
          <p className="mt-3 text-sm font-medium">No articles found</p>
          <p className="text-xs text-muted-foreground">Try a different search or category.</p>
        </div>
      )}
    </div>
  );
}
