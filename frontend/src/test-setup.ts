import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom has no layout: scrolling to the evidence block is a no-op in unit tests.
Element.prototype.scrollIntoView = () => undefined;

afterEach(() => {
  cleanup();
});
