import { NavLink, Outlet } from "react-router";

export function Layout() {
  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">
          Saarthi <span className="brand__ai">AI</span>
        </span>
        <nav aria-label="Main" className="nav">
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/documents">Documents</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/ask">Ask</NavLink>
          <NavLink to="/schemas">Schemas</NavLink>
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
