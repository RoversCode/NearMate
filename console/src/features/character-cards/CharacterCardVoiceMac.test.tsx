import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { CharacterCardPage } from "./CharacterCardPage";
import { createCharacterCardPayload, createCharacterCardsPayload } from "../../test/characterCardFixtures";

vi.mock("../../../../shared/platformDefaults", async (load) => ({
  ...await load<typeof import("../../../../shared/platformDefaults")>(),
  isMac: true
}));

it("Mac 音色克隆能单独设置结束保护，续说和贪心模式不能开启", () => {
  render(
    <CharacterCardPage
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
  fireEvent.change(screen.getByLabelText("语音模型"), { target: { value: "moss-tts-nano-onnx" } });
  const field = screen.getByLabelText("模型专属推理参数（JSON）") as HTMLTextAreaElement;
  const choice = screen.getByLabelText("MOSS 结束保护") as HTMLSelectElement;
  expect(choice.value).toBe("default");
  fireEvent.change(field, { target: { value: '{"mode":0,"audio_top_k":30}' } });
  fireEvent.change(choice, { target: { value: "on" } });
  expect(JSON.parse(field.value)).toEqual({ mode: 0, audio_top_k: 30, end_guard: true });
  fireEvent.change(choice, { target: { value: "off" } });
  expect(JSON.parse(field.value).end_guard).toBe(false);
  fireEvent.change(choice, { target: { value: "default" } });
  expect(JSON.parse(field.value)).toEqual({ mode: 0, audio_top_k: 30 });
  for (const value of ['{"mode":1}', '{"do_sample":false}', "{"]) {
    fireEvent.change(field, { target: { value } });
    expect(choice.querySelector<HTMLOptionElement>('[value="on"]')!.disabled).toBe(true);
  }
  fireEvent.change(screen.getByLabelText("语音模型"), { target: { value: "voxcpm2-gguf" } });
  expect(screen.queryByLabelText("MOSS 结束保护")).toBeNull();
});
