import React from "react";

interface RouteErrorBoundaryProps {
  children: React.ReactNode;
}

interface RouteErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

export default class RouteErrorBoundary extends React.Component<
  RouteErrorBoundaryProps,
  RouteErrorBoundaryState
> {
  constructor(props: RouteErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): RouteErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error): void {
    console.error(error);
  }

  render() {
    if (this.state.hasError) {
      return (
        <section className="panel">
          <p className="panel-error">
            Something went wrong on this page.{" "}
            <button
              className="retry-btn"
              onClick={() => {
                window.location.reload();
              }}
            >
              Reload
            </button>
          </p>
        </section>
      );
    }

    return this.props.children;
  }
}
