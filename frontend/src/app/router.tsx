import { createBrowserRouter } from "react-router";
import { Dashboard } from "../features/dashboard/Dashboard";
import { Layout, NotFound } from "./Layout";

export const routes = [
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: <Dashboard /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export const router = createBrowserRouter(routes);
