import { Routes, Route, NavLink, Navigate } from "react-router";
import RootFoldersSection from "./RootFoldersSection";
import QualityProfilesSection from "./QualityProfilesSection";
import CustomFormatsSection from "./CustomFormatsSection";
import MediaServerSection from "./MediaServerSection";
import TmdbSection from "./TmdbSection";
import FanartSection from "./FanartSection";
import IndexersSection from "./IndexersSection";
import DownloadClientSection from "./DownloadClientSection";
import ReleaseProfilesSection from "./ReleaseProfilesSection";
import DelayProfileSection from "./DelayProfileSection";
import UsersSection from "./UsersSection";
import RequestsSection from "./RequestsSection";
import ImportListsSection from "./ImportListsSection";
import NotificationsSection from "./NotificationsSection";
import MigrationSection from "./MigrationSection";

export type SettingsTab =
  | "media"
  | "indexers"
  | "download-client"
  | "media-server"
  | "profiles"
  | "users"
  | "requests"
  | "lists"
  | "notifications"
  | "migrate";

const TAB_ITEMS: { key: SettingsTab; label: string; path: string }[] = [
  { key: "media", label: "Media", path: "/settings/media" },
  { key: "indexers", label: "Indexers", path: "/settings/indexers" },
  { key: "download-client", label: "Download client", path: "/settings/download-client" },
  { key: "media-server", label: "Media Server", path: "/settings/media-server" },
  { key: "profiles", label: "Profiles", path: "/settings/profiles" },
  { key: "users", label: "Users", path: "/settings/users" },
  { key: "requests", label: "Requests", path: "/settings/requests" },
  { key: "lists", label: "Lists", path: "/settings/lists" },
  { key: "notifications", label: "Notifications", path: "/settings/notifications" },
  { key: "migrate", label: "Migrate", path: "/settings/migrate" },
];

export default function SettingsPage() {
  return (
    <Routes>
      <Route path="*" element={<RedirectSettings />} />
    </Routes>
  );
}

function RedirectSettings() {
  return (
    <div>
      <nav className="settings-tabs" role="tablist" aria-label="Settings tabs">
        {TAB_ITEMS.map((item) => (
          <NavLink
            key={item.key}
            to={item.path}
            role="tab"
            className={({ isActive }) => `settings-tab${isActive ? " settings-tab--active" : ""}`}
          >
            {item.label}
          </NavLink>
        ))}
      </nav>
      <Routes>
        <Route path="/media/*" element={<MediaSection />} />
        <Route path="/indexers" element={<IndexersSection />} />
        <Route path="/download-client" element={<DownloadClientSection />} />
        <Route path="/media-server" element={<MediaServerSection />} />
        <Route path="/jellyfin" element={<Navigate to="/settings/media-server" replace />} />
        <Route path="/profiles" element={<ProfilesSection />} />
        <Route path="/users" element={<UsersSection />} />
        <Route path="/requests" element={<RequestsSection />} />
        <Route path="/lists" element={<ImportListsSection />} />
        <Route path="/notifications" element={<NotificationsSection />} />
        <Route path="/migrate" element={<MigrationSection />} />
        <Route path="/logs" element={<Navigate to="/system" replace />} />
        <Route path="*" element={<Navigate to="/settings/media" replace />} />
      </Routes>
    </div>
  );
}

function MediaSection() {
  return (
    <>
      <TmdbSection />
      <FanartSection />
      <RootFoldersSection />
      <QualityProfilesSection />
      <CustomFormatsSection />
    </>
  );
}

function ProfilesSection() {
  return (
    <>
      <ReleaseProfilesSection />
      <DelayProfileSection />
    </>
  );
}
