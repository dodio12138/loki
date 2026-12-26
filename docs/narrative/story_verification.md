# 故事标注对照原作：核对记录

2026-12-26　24 篇全部对照过原作（或公版译本）：**23 篇可用，1 篇剔除**。可用的 23 篇里，5 篇有事实错误，都已在副本里改正。

## 做法

1. 由**没见过标注**的代理去读原作，按讲述顺序复述并回答具体问题，免得顺着标注说“对”。
2. 拿复述和标注逐个事件对照：事实、讲述顺序、目击者、认知。
3. 对不上的地方，回到原文语言再查一次，分清是标注错还是译本不同。
4. 标注原文不动，修正版另存 `data/narrative/story_traces/verified/`（本机，不入库），都通过格式检查。

结论仍由模型得出，不算人工审核。

## 结果

标“有错”的是会误导训练的事实错误；“小改”是措辞或补注。

| 故事 | 事件 | 结果 | 核对依据 |
|---|---:|---|---|
| 安德罗克勒斯与狮子 | 18 | **有错**，已改 | Gellius 5.14：[Rolfe 英译](https://www.perseus.tufts.edu/hopper/text?doc=Perseus%3Atext%3A2007.01.0072%3Abook%3D5%3Achapter%3D14)、[拉丁原文](https://www.thelatinlibrary.com/gellius/gellius5.shtml) |
| 达蒙与皮西厄斯 | 13 | **有错**，已改 | [Taylor 译 Iamblichus 第 33 章](https://www.gutenberg.org/ebooks/63300) |
| 错斩崔宁 | 17 | **有错**，已改 | [醒世恒言第 33 卷](https://zh.wikisource.org/wiki/醒世恆言/第33卷) |
| 灰阑记 | 16 | **有错**，已改，补 4 个事件 | [Julien 1832 年法译本](https://archive.org/stream/india.history.resource.37531/37531_djvu.txt)，没找到中文全文 |
| 人民公敌 | 19 | **有错**，已改 | [Sharp 英译](https://www.gutenberg.org/files/2446/2446-h/2446-h.htm) |
| 查第格：狗和马 | 20 | 漏 1 个重要事件，已补 | [法文原文](https://fr.wikisource.org/wiki/Zadig/Chapitre_III)、[1749 年英译](https://www.gutenberg.org/ebooks/18972) |
| 不来梅的音乐家 | 18 | 小改 | [KHM 27](https://sites.pitt.edu/~dash/grimm027.html) |
| 拔萝卜 | 11 | 小改 | [Афанасьев № 89](https://ru.wikisource.org/wiki/Народные_русские_сказки_(Афанасьев)/Репка) |
| 莫格街凶杀案 | 24 | 补注 | en.wikisource，Poe《Tales》 |
| 利西翠妲 | 19 | 补注 | [Lindsay 英译](https://www.gutenberg.org/files/7700/7700-h/7700-h.htm) |
| 孙权决计破曹 | 19 | 补注 | [三国演义第 43](https://zh.wikisource.org/wiki/三國演義/第043回)、[44 回](https://zh.wikisource.org/wiki/三國演義/第044回) |
| 渔夫和他的妻子 | 18 | 无误 | [KHM 19](https://sites.pitt.edu/~dash/grimm019.html) |
| 名字古怪的小矮人 | 20 | 无误 | [KHM 55](https://sites.pitt.edu/~dash/grimm055.html) |
| 哈默尔恩的花衣吹笛人 | 16 | 无误 | [各版本汇编](https://sites.pitt.edu/~dash/hameln.html) |
| 给猫挂铃铛 | 8 | 无误 | Odo（Perry 613）、[Jacobs](https://www.gutenberg.org/ebooks/28) |
| 红发会 | 17 | 无误 | sherlock-holm.es 英文原文 |
| 蓝宝石案 | 20 | 无误 | 同上 |
| 斑点带子案 | 19 | 无误 | 同上 |
| 快乐王子 | 20 | 无误 | en.wikisource |
| 项链 | 20 | 无误 | fr.wikisource《La Parure》 |
| 中山狼传 | 21 | 无误 | [维基文库](https://zh.wikisource.org/wiki/中山狼傳) |
| 智取生辰纲 | 19 | 无误 | 水浒传（120 回本）第 14–[16 回](https://zh.wikisource.org/wiki/水滸傳_(120回本)/第016回) |
| 俄狄浦斯王 | 20 | 无误 | [Storr 英译](https://www.gutenberg.org/files/31/31-h/31-h.htm) |
| 石头汤 | 12 | **剔除** | [七个公版版本](https://sites.pitt.edu/~dash/type1548.html) |

**事实错误改了什么**

- **安德罗克勒斯**：标注写皇帝赦免了他。原文是应众人请求释放，狮子归他是民众投票。
- **达蒙**：标注写狄奥尼修斯设局。原文是他身边的人设局、有人出面指控，他本人知不知情没写。
- **错斩崔宁**：标注写妻子发现尸体，原文是邻居。原审和后来的新任府尹被并成一个人，已拆开；补上原审被革职。
- **灰阑记**：标注写初审官采信证言并用刑。原文里州官自称不会断案，把案子推给赵令史，**是奸夫本人审讯录供**。另补：衣饰诬陷、海棠选择见官、兄长相认、包拯开堂前已起疑。
- **人民公敌**：标注写大会表决禁止医生谈水质。原文里动议没有付诸表决，医生打断后自己改了话题。

**为什么剔除石头汤**：标注的结构是“全村各出一点、一起分享”。找到的七个公版版本都是一个外来者哄骗一户人家，对不上，也就没有公版依据。原因写在 `verified/excluded.json`。

**较小的改动**：查第格补了祭司主张烧死他，讲述顺序也改了；不来梅改了“鬼”和回去查看的人，狗、驴、公鸡的反击仍合成一个事件；拔萝卜里只有老奶奶是被叫来的。

## 看出来的规律

1. **主线可靠，错集中在“谁做的”。** 5 处里有 4 处是行动者标错，1 处是把没发生的表决写成发生了。格式检查查不出这类错。
2. **短而有名的故事不一定更准。** 长篇小说和戏剧里，三国、水浒、俄狄浦斯都没有事实错误；很短的达蒙反而有。
3. **“读者何时知道”按哪个顺序算，已定死。** 角色按实际发生的先后，读者按讲述的先后。标注本身没错，是转换程序一律按发生顺序去读，会让读者提前知道后来才讲的事。已改并加了测试，不需要重标。
4. **要核到原文语言或两个译本，读原作的代理也会错。** 查第格的 398 盎司只看英译会被冤枉；人民公敌和利西翠妲的第一份复述前后矛盾，都回原文再查了一次。

## 没有核的

- **因果**只通读过，没有逐条找原文依据；**依赖**的结局标签也没有逐条核。
- 决策点和替代走向没有核，它们本来就暂不使用。
- 灰阑记只核到法译本，且有两处各约 80 字没读到。
- 俄狄浦斯、人民公敌、利西翠妲、达蒙只核了一个英译本，没有核原文语言。

# 第二批（story-trace/2，先读原作再标）

做法和上面一样：没见过标注的代理先读原作，再逐条对照。规则见 [story_prompt_v2.md](story_prompt_v2.md)，选题见 [story_picks.json](story_picks.json)。

| 故事 | 事件 | 结果 | 核对依据 |
|---|---:|---|---|
| 麦琪的礼物 | 21 | 无误 | en.wikisource |
| 鹰溪桥上 | 22 | 无误 | en.wikisource |
| 竹林中 | 22 | 无误 | [ja.wikisource](https://ja.wikisource.org/wiki/藪の中) |
| 祝福 | 22 | 事件无误；删掉 1 条导演安排，它替四婶作了决定 | [zh.wikisource](https://zh.wikisource.org/wiki/祝福) |
| 范进中举 | 22 | 无误 | zh.wikisource 儒林外史第 3 回 |
| 猴爪 | 22 | 无误 | en.wikisource |
| 白苍鹭 | 22 | 无误 | en.wikisource |
| 生火 | 22 | 无误 | en.wikisource，1908 年版 |
| 促织 | 22 | 无误 | zh.wikisource 聊斋志异第 4 卷 |
| 枕中记 | 22 | 无误 | zh.wikisource |
| 一个人需要多少土地 | 22 | 无误 | en.wikisource，Maude 英译 |
| 外套 | 22 | 无误；两个官员是否同一人存疑 | en.wikisource，Field 英译。这个译本给两人用了同一头衔，俄文原文没核到 |
| 海的女儿 | 22 | 无误 | Hersholt 英译 |
| 带小狗的女人 | 22 | 无误 | Garnett 英译 |
| 杜十娘 | 22 | 无误 | zh.wikisource 警世通言第 32 卷 |
| 皇帝的新装 | 20 | 无误 | Hersholt 英译 |
| 窦娥冤 | 22 | 无误 | zh.wikisource |
| 赵氏孤儿 | 22 | 无误 | zh.wikisource |
| 鸿门宴 | 22 | 无误 | zh.wikisource 史记卷 7 |
| 打赌 | 22 | 无误 | Garnett 英译 |
| 驿站长 | 22 | 事件无误；1 条悬念的类型标签不合规，改为 setup | ru.wikisource 俄文原文 |
| 园会 | 22 | 事件无误；改掉一处夹杂的英文 | Gutenberg 1429 |

到目前 22 篇 481 个事件没有发现事实错误（第一批 23 篇有 5 篇出错）。这是模型对模型的核对，复述没提到的细节不算核过，所以不能说错误率为零。前两篇的模型名写错，已按页面改成 GPT-6.3 Astra。导演安排里有个别条目偏弱：它把人物自己的提问写成了导演给的场合（鹰溪桥上 e5）。

