import DeparturesPanel from "./DeparturesPanel";
import DiskPanel from "./DiskPanel";
import NeedsAttentionPanel from "./NeedsAttentionPanel";
import RecentlyAddedPanel from "./RecentlyAddedPanel";
import ThisWeekPanel from "./ThisWeekPanel";
import RequestsPanel from "./RequestsPanel";
import DiscoverRowPanel from "../discover/DiscoverRowPanel";
import { WatchingPanel } from "../sessions/NowPlaying";
import { isManager } from "../roles";
import SetupChecklist from "./SetupChecklist";

export default function HomePage({
  role,
  setupState,
}: {
  role?: string | null;
  setupState?: string | null;
}) {
  const manager = isManager(role);
  const requester = role === "requester";
  const plain = !manager && !requester;
  const showChecklist = role === "admin" && setupState === "checklist";

  return (
    <div className="home-grid">
      <div className="home-main">
        {showChecklist && <SetupChecklist />}
        <WatchingPanel role={role} />
        {manager && <DeparturesPanel role={role} />}
        {manager && <RecentlyAddedPanel role={role} />}
        {requester && (
          <RequestsPanel title="My requests" emptyText="Nothing requested yet." />
        )}
        {(requester || plain) && (
          <>
            <DiscoverRowPanel row="trending" title="Trending this week" />
            <DiscoverRowPanel row="popular-movies" title="Popular movies" />
          </>
        )}
      </div>
      <div className="home-sidebar">
        {manager && <RequestsPanel title="Requests" emptyText="No requests yet." />}
        {manager && <NeedsAttentionPanel role={role} hideSetup={showChecklist} />}
        {manager && <ThisWeekPanel />}
        {role === "admin" && <DiskPanel role={role} />}
      </div>
    </div>
  );
}