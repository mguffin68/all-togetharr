import { useEffect, type ReactNode } from "react";
import SetupFrame from "../setup/SetupFrame";
import MobileSiteLink from "../shell/MobileSiteLink";

export interface SignedOutFrameProps {
  documentTitle: string;
  children: ReactNode;
}

export default function SignedOutFrame({ documentTitle, children }: SignedOutFrameProps) {
  useEffect(() => {
    document.title = documentTitle;
    return () => {
      document.title = "All-Togetharr";
    };
  }, [documentTitle]);

  return (
    <SetupFrame title="All-Togetharr">
      <MobileSiteLink />
      {children}
    </SetupFrame>
  );
}
