import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { describe, expect, it } from "vitest";

import App from "./App.vue";

describe("App", () => {
  it("renders routed content", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: "/",
          component: { template: "<h1>遗脉 HeritageLink</h1>" },
        },
      ],
    });
    await router.push("/");
    await router.isReady();

    const wrapper = mount(App, { global: { plugins: [router] } });

    expect(wrapper.find("h1").text()).toBe("遗脉 HeritageLink");
  });
});
