import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import AppIcon, { type AppIconName } from "./app-icon.vue";

describe("AppIcon", () => {
  it("renders a single svg root with default size and aria-hidden", () => {
    const wrapper = mount(AppIcon, { props: { name: "search" } });
    const svg = wrapper.find("svg");

    expect(svg.exists()).toBe(true);
    expect(svg.attributes("viewBox")).toBe("0 0 24 24");
    expect(svg.attributes("width")).toBe("17");
    expect(svg.attributes("height")).toBe("17");
    expect(svg.attributes("fill")).toBe("none");
    expect(svg.attributes("stroke")).toBe("currentColor");
    expect(svg.attributes("stroke-width")).toBe("1.6");
    expect(svg.attributes("stroke-linecap")).toBe("round");
    expect(svg.attributes("stroke-linejoin")).toBe("round");
    expect(svg.attributes("aria-hidden")).toBe("true");
    expect(svg.find("circle").exists()).toBe(true);
    expect(svg.find("path").attributes("d")).toBe("m21 21-4.3-4.3");
  });

  it("renders distinct inner shapes for different icon names", () => {
    const cases: Array<{ name: AppIconName; selector: string; count: number }> = [
      { name: "grid", selector: "rect", count: 4 },
      { name: "upload", selector: "polyline", count: 1 },
      { name: "plus", selector: "path", count: 2 },
      { name: "sliders", selector: "line", count: 9 },
      { name: "shield", selector: "path", count: 2 },
      { name: "compass", selector: "circle", count: 1 },
      { name: "arrow-right", selector: "path", count: 2 },
    ];

    for (const item of cases) {
      const wrapper = mount(AppIcon, { props: { name: item.name } });
      expect(wrapper.findAll(item.selector)).toHaveLength(item.count);
    }
  });

  it("applies custom size and sparkles paths", () => {
    const wrapper = mount(AppIcon, { props: { name: "sparkles", size: 24 } });
    expect(wrapper.find("svg").attributes("width")).toBe("24");
    expect(wrapper.find("svg").attributes("height")).toBe("24");
    expect(wrapper.findAll("path")).toHaveLength(5);
  });
});
