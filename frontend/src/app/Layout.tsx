import { NavLink, Outlet } from "react-router";

export function Layout() {
  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">
          Saarthi <span className="brand__ai">AI</span>
        </span>
        <nav aria-label="Main">
          <NavLink to="/" end>
            Dashboard
          </NavLink>
        </nav>
      </header>
      <main className="content">
        <Outlet />
      </main>
    </div>
  );
}

export function NotFound() {
  return (
    <>
      <h1>Page not found</h1>
      <p>
        <NavLink to="/">Back to the dashboard</NavLink>
      </p>
    </>
  );
}
