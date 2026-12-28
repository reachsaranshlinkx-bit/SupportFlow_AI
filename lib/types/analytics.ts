export interface DailyTicketVolumePoint {
  date: string;
  count: number;
}

export interface CategoryDistributionPoint {
  category: string;
  count: number;
}

export interface WorkspaceAnalyticsResponse {
  start_date: string;
  end_date: string;
  total_tickets: number;
  open_tickets: number;
  resolved_tickets: number;
  avg_first_response_seconds: number | null;
  daily_volume: DailyTicketVolumePoint[];
  category_distribution: CategoryDistributionPoint[];
}
