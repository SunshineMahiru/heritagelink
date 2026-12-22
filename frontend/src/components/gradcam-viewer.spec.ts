import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GradCamViewer from "./gradcam-viewer.vue";

describe("GradCamViewer", () => {
  it("shows a degraded placeholder when no heatmap is available", () => {
    const wrapper = mount(GradCamViewer, {
      props: { originalUrl: "/api/v1/files/original.jpg", heatmapUrl: null },
    });

    expect(wrapper.find("[data-testid='gradcam-degraded']").exists()).toBe(true);
    expect(wrapper.text()).toContain("热力图不可用");
    expect(wrapper.findAll("img")).toHaveLength(0);
  });

  it("switches between overlay, original and compare views", async () => {
    const wrapper = mount(GradCamViewer, {
      props: {
        originalUrl: "/api/v1/files/original.jpg",
        heatmapUrl: "/api/v1/files/heatmap.png",
        imageAlt: "青花梅瓶",
      },
    });

    expect(wrapper.find("[data-testid='gradcam-stage-heat']").exists()).toBe(true);
    const buttons = wrapper.findAll("button");
    expect(buttons.map((button) => button.text())).toEqual(["热力图叠加", "原图", "并排对比"]);

    await buttons[2].trigger("click");
    expect(wrapper.find("[data-testid='gradcam-stage-compare']").exists()).toBe(true);
    expect(wrapper.findAll("[data-testid='gradcam-stage-compare'] img")).toHaveLength(2);

    await buttons[1].trigger("click");
    expect(wrapper.find("[data-testid='gradcam-stage-origin']").exists()).toBe(true);
  });
});
