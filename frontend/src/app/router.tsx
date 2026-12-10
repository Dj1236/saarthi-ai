import { createBrowserRouter } from "react-router";
import { Dashboard } from "../features/dashboard/Dashboard";
import { DocumentDetail } from "../features/document/DocumentDetail";
import { Library } from "../features/library/Library";
import { Layout, NotFound } from "./Layout";

export const routes = [
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: <Dashboard /> },
      { path: "documents", element: <Library /> },
      { path: "documents/:id", element: <DocumentDetail /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export const router = createBrowserRouter(routes);
