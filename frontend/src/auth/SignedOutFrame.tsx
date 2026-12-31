import { useEffect, type ReactNode } from "react";
import SetupFrame from "../setup/SetupFrame";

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

  return <SetupFrame title="All-Togetharr">{children}</SetupFrame>;
}
