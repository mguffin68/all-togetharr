import { Link } from "react-router";

export default function MobileSiteLink() {
  if (!document.documentElement.hasAttribute("data-phone")) {
    return null;
  }
  return (
    <Link
      to="/m/discover"
      className="link inline-flex min-h-11 items-center"
      onClick={() => {
        try {
          sessionStorage.removeItem("all-togetharr.site");
        } catch {
          // The choice may already be gone; navigation still applies.
        }
      }}
    >
      Open mobile site
    </Link>
  );
}
