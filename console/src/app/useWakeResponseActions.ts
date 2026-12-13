import type { WakeResponseConfig, WakeResponseGeneratedTexts, WakeResponseItem } from "../api/contracts/wakeResponse";
import {
  deleteWakeResponseItem,
  generateWakeResponseTexts,
  synthesizeWakeResponseItem,
  saveWakeResponseConfig
} from "../api/services/wakeResponse";
import type { ConsoleActionContext } from "./consoleActionTypes";

export type WakeResponseActionsState = {
  handleDeleteWakeResponseItem: (cardId: string, itemId: string) => Promise<void>;
  handleGenerateWakeResponse: (cardId: string) => Promise<WakeResponseGeneratedTexts>;
  handleSynthesizeWakeResponse: (cardId: string, itemId: string, bucket: string, text: string) => Promise<WakeResponseItem>;
  handleSaveWakeResponse: (cardId: string, config: WakeResponseConfig) => Promise<WakeResponseConfig>;
};

/**
 * 管理唤醒回复配置的保存动作。
 *
 * Args:
 *   context: 控制台公共上下文。
 *
 * Returns:
 *   唤醒回复的删除、单行合成和保存接口。
 */
export function useWakeResponseActions({ baseUrl, setConsoleData }: ConsoleActionContext): WakeResponseActionsState {
  async function handleDeleteWakeResponseItem(cardId: string, itemId: string): Promise<void> {
    await deleteWakeResponseItem(baseUrl, cardId, itemId);
    setConsoleData((currentData) => {
      if (currentData.wakeResponseCardId !== cardId) {
        return currentData;
      }
      const currentBuckets = currentData.wakeResponseConfig.buckets;
      return {
        ...currentData,
        wakeResponseConfig: {
          buckets: {
            morning: currentBuckets.morning.filter((item) => item.id !== itemId),
            afternoon: currentBuckets.afternoon.filter((item) => item.id !== itemId),
            evening: currentBuckets.evening.filter((item) => item.id !== itemId),
            night: currentBuckets.night.filter((item) => item.id !== itemId)
          }
        }
      };
    });
  }

  async function handleSynthesizeWakeResponse(
    cardId: string,
    itemId: string,
    bucket: string,
    text: string
  ): Promise<WakeResponseItem> {
    const synthesizedItem = await synthesizeWakeResponseItem(baseUrl, cardId, itemId, bucket, text);
    setConsoleData((currentData) => {
      if (currentData.wakeResponseCardId !== cardId) {
        return currentData;
      }
      const bucketKey = bucket as keyof WakeResponseConfig["buckets"];
      const existingItems = currentData.wakeResponseConfig.buckets[bucketKey];
      if (!Array.isArray(existingItems)) {
        return currentData;
      }
      const hasItem = existingItems.some((item) => item.id === synthesizedItem.id);
      return {
        ...currentData,
        wakeResponseConfig: {
          buckets: {
            ...currentData.wakeResponseConfig.buckets,
            [bucketKey]: hasItem
              ? existingItems.map((item) => (item.id === synthesizedItem.id ? synthesizedItem : item))
              : [...existingItems, synthesizedItem]
          }
        }
      };
    });
    return synthesizedItem;
  }

  async function handleSaveWakeResponse(cardId: string, config: WakeResponseConfig): Promise<WakeResponseConfig> {
    const nextConfig = await saveWakeResponseConfig(baseUrl, cardId, config);
    setConsoleData((currentData) => {
      if (currentData.wakeResponseCardId !== null && currentData.wakeResponseCardId !== cardId) {
        return currentData;
      }
      return {
        ...currentData,
        wakeResponseCardId: cardId,
        wakeResponseConfig: nextConfig
      };
    });
    return nextConfig;
  }

  return {
    handleDeleteWakeResponseItem,
    handleGenerateWakeResponse: (cardId) => generateWakeResponseTexts(baseUrl, cardId),
    handleSynthesizeWakeResponse,
    handleSaveWakeResponse
  };
}
