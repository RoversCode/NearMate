"""Limited, one-to-one ASR spelling variants for local comparisons. Never rewrite the transcript."""

# The same Mandarin audio can yield “项目会”, “项目會” or “項目會”. Only fold the
# characters used by the reminder/consent vocabulary. Keep names and original evidence intact.
_VARIANTS = str.maketrans(
    "會議項幾麼開時點鐘兩過個間週禮號於從調變換後遲順簽約為現將確"
    "認請幫煩這條聲聽說別動樣舊對還實給設鬧鈴計數問讓來沒無萬暫選"
    "斷與關業領導學誰舉譯練習詞寫記錯儲訊參評審組論匯報產發佈見訪"
    "試談預戶門訓課轉鐵機車準備診複醫藥術檢處療懷體碼鑰證帳銀話電"
    "資錢權隱錄檔",
    "会议项几么开时点钟两过个间周礼号于从调变换后迟顺签约为现将确"
    "认请帮烦这条声听说别动样旧对还实给设闹铃计数问让来没无万暂选"
    "断与关业领导学谁举译练习词写记错储讯参评审组论汇报产发布见访"
    "试谈预户门训课转铁机车准备诊复医药术检处疗怀体码钥证帐银话电"
    "资钱权隐录档",
)


def comparison_text(text: str) -> str:
    """Match equivalent time, event, and permission phrases regardless of ASR script."""
    return text.translate(_VARIANTS)
