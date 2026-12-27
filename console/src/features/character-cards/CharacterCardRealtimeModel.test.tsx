import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { CharacterCardPage } from "./CharacterCardPage";
import { createCharacterCardPayload, createCharacterCardsPayload } from "../../test/characterCardFixtures";
import { ttsModelsFixture } from "../../test/ttsSetupFixtures";

const real = "breeze-tts-2-realtime-apple";
const label = "StreamVox 24k 实时版（源自 Breeze TTS 2）";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderPage(available: boolean) {
  const models = available ? [{ ...ttsModelsFixture[0], model_id: real, display_name: label }] : ttsModelsFixture;
  const fetcher = vi.fn(
    async () => new Response(JSON.stringify({ provider: "local_streamvox", configured_model: null, models }))
  );
  vi.stubGlobal("fetch", fetcher);
  render(
    <CharacterCardPage
      baseUrl="http://localhost"
      activeCard={createCharacterCardPayload()}
      cardsPayload={createCharacterCardsPayload()}
      isLoading={false}
      onActivate={vi.fn()}
      onClone={vi.fn()}
      onSave={vi.fn()}
    />
  );
  fireEvent.click(screen.getByRole("button", { name: /火花/ }));
  fireEvent.click(screen.getByRole("button", { name: "语音绑定" }));
  return fetcher;
}

it("在支持的机器上为角色绑定实时版，仍使用同一套 Breeze 指令", async () => {
  renderPage(true);
  expect(await screen.findByRole("option", { name: label })).toBeTruthy();
  const selector = screen.getByLabelText("语音模型") as HTMLSelectElement;
  fireEvent.change(selector, { target: { value: real } });
  expect(selector.value).toBe(real);
  expect(screen.getByText(/Breeze TTS 2.*instruction/)).toBeTruthy();
  expect(screen.getByRole("option", { name: /原版/ })).toBeTruthy();
});

it("后端没有实时变体时，不给其他机器显示不可用的角色选项", async () => {
  const fetcher = renderPage(false);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("option", { name: label })).toBeNull();
});
