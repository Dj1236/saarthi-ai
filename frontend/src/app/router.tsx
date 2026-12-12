import { createBrowserRouter } from "react-router";
import { Ask } from "../features/ask/Ask";
import { Dashboard } from "../features/dashboard/Dashboard";
import { DocumentDetail } from "../features/document/DocumentDetail";
import { ExtractionWorkspace } from "../features/extraction/ExtractionWorkspace";
import { Library } from "../features/library/Library";
import { Schemas } from "../features/schemas/Schemas";
import { Search } from "../features/search/Search";
import { Layout, NotFound } from "./Layout";

export const routes = [
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: <Dashboard /> },
      { path: "documents", element: <Library /> },
      { path: "documents/:id", element: <DocumentDetail /> },
      { path: "documents/:id/extract", element: <ExtractionWorkspace /> },
      { path: "search", element: <Search /> },
      { path: "ask", element: <Ask /> },
      { path: "schemas", element: <Schemas /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export const router = createBrowserRouter(routes);
