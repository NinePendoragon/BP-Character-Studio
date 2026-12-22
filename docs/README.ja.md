# BP Character Studio

[简体中文](../README.md) · **日本語** · [English](README.en.md)

『BLUE PROTOCOL』のローカルセーブから、Blender で編集できるキャラクターモデルを書き出します。メッシュ、アーマチュア、マテリアル、テクスチャはキャラクターごとに 1 つの `.blend` にまとまります。衣装や色を変えたり、ゲームのモーションを追加したり、PC 版 VRChat 用の試着パッケージを作成したりできます。

**[Windows x64 安定版 v0.1.18 をダウンロード](https://github.com/NinePendoragon/BP-Character-Studio/releases/download/v0.1.18/BP-Character-Studio-v0.1.18.zip)** · [更新履歴](https://github.com/NinePendoragon/BP-Character-Studio/releases) · [プラグイン](#プラグイン) · [困ったときは](#困ったときは)

## 初めてのエクスポート

[Blender 4.4](https://download.blender.org/release/Blender4.4/)（4.4.1 推奨）、ゲームデータを読み込める [UModel](https://www.gildor.org/en/projects/umodel)、『BLUE PROTOCOL』のゲームファイルをご用意ください。外見の設定はセーブから、モデルとテクスチャはゲームファイルから読み込みます。

1. ZIP を書き込み可能なフォルダーにすべて展開し、`BP-Character-Studio.exe` を起動します。
2. 「セーブを選択」でキャラクターの JSON を開きます。[BPO](https://github.com/epstomai/BPO) のオフラインモードでは、`BPLocalRun.exe` と同じフォルダーにある `data\state` を確認してください。
3. 「必要なツールとパス」で `blender.exe`、UModel、`.pak` が入った `BLUEPROTOCOL\Content\Paks` を指定します。UModel に付属する DLL は実行ファイルと一緒に置いてください。
4. キャラクターを 1 人選んで「エクスポート開始」を押します。完了後に「出力先を開く」を押すと、`output` 内でキャラクター番号と日時からファイルを探せます。

初回はキャッシュを作成します。モーションを追加すると処理時間とファイルサイズが増えるため、まずはモデルの外見をご確認ください。

| 目的 | 設定 |
| --- | --- |
| 装着中の耳飾りや尻尾を再現 | 「アクセサリーを含める」をオン |
| 輪郭線やマテリアルを調整 | 身体と衣装の線幅を個別に設定できます。基本マテリアルで始めるには「レンダリング（キャラメイクの昼光）」をオフ |
| 動作や表情を再生 | 「ゲームのモーションを含める」をオン |
| PC 版 VRChat で試着 | 「VRChat PC 用の試着パッケージも生成」をオン |

## プラグイン

右上の「プラグイン」で使いたいものにチェックを入れ、「選択を適用」を押します。導入後は個別に更新を確認できます。チェックを外して適用すると、設定と生成済みファイルを残してプログラムを削除します。

### ChillBP Launcher

Steam 版『Chill with You: Lo-Fi Story』に自分のキャラクターを登場させる非公式ツールです。Blender 4.4.x と .NET Framework 4.8 が必要です。初回は [XIAOYAO7412 さんのリリースページ](https://github.com/XIAOYAO7412/ChillBP-Launcher/releases)からダウンロードし、ファイルを検証します。

1. 出力結果から `.blend` を選び、「ChillBP とモデルの場所を開く」を押します。エクスプローラーで選択されたファイルをランチャーにドロップします。まばたきや口の動きが必要な場合は、出力時にモーションを含めてください。
2. ゲームと Blender のパスを確認し、変換後のプレビューを確認します。ゲームを終了して「应用选中模型」を押し、Steam から起動します。
3. **プラグインの削除やゲームの更新の前に**、ゲームを終了し、ChillBP の「还原原版」で元に戻してください。ランチャーを削除してもゲームは復元されません。`plugins/chillbp/Models` は残ります。

[ChillBP の使い方とお問い合わせ](https://github.com/XIAOYAO7412/ChillBP-Launcher#readme)

### L4D2 MOD 工房

同梱の工房はオフラインで導入できます。出力したモデルを選び、「L4D2 MOD 工房 に送る」を押します。工房で Blender 4.4 と『Left 4 Dead 2』の場所を設定し、Steam の Left 4 Dead 2 Authoring Tools を導入します。生存者を選んで「生成 MOD」を押すと、`plugins/l4d2/output` に VPK が保存されます。

## 試着と染色

- キャラクターを 1 人、または Studio のモデルを選んで「試着と染色」を開きます。名前や番号で検索でき、ドラッグで回転、ホイールで拡大縮小できます。アイコンがない場合はアイテムデータに BPO フォルダーか `data\pack` を指定します。
- 「.blend を保存」または「VRChat に出力」で新しいモデルを作成します。元のファイルは残ります。外見データから組み直すため、手動で編集したメッシュ、ノード、モーションは引き継がれません。
- 衣装や髪型を差し替えるには、対応する `.pak` を `Paks\~mods` に置き、「MOD を有効にする」をオンにして再読み込みします。対象の装備を着用したセーブから再出力してください。元の外見に戻すには MOD をオフにして再出力します。

## Blender でポーズをつける

マテリアルプレビューで外見を確認します。`Character root` で全体を移動し、`Character` の「角色控制」モディファイアーで向きや輪郭線を調整します。`Character Pose` を選び、ポーズモードでボーンを動かします。

ポーズ用パネルを使う場合は「編集 → プリファレンス → アドオン → ディスクからインストール」で `blender-addons/BP-Pose-Studio.zip` を展開せずに指定します。有効にして 3D ビューで **N → BP 姿势 → 动作与站姿** を開きます。スペースキーで再生し、「定格」でポーズを固定できます。

## PC 版 VRChat で試着

1. [VCC](https://vcc.docs.vrchat.com/) で Windows 用の Avatars プロジェクトを作り、VRChat SDK - Avatars を導入します。Unity で `.unitypackage` をすべてインポートし、コンパイルの完了を待ちます。
2. **Tools → BP Character Studio → 打开导出的 VRChat 角色** で日時と短い識別コードを確認します。「创建角色」で作成するか、「打开场景」でシーンを開きます。
3. 新規アバターは `BP Character Studio/lilToon Daylight` を使用します。lilToon がない場合は、案内に従って同梱版を導入するか、あらかじめ VCC で導入してください。
4. **VRChat SDK → Show Control Panel → Builder → Build & Test** でローカルの PC 版 VRChat から確認します。

手動編集を残す場合は「既存の .blend → 試着パッケージを作成」を選択します。元のメッシュ、アーマチュア、モディファイアー、表情データを残してください。新しいメッシュやマテリアルの変更を反映するには、セーブから再出力して新しいアバターのフォルダーを開きます。

## 困ったときは

- **出力に失敗する、部品が足りない**　ログで具体的なエラーと部品名を確認し、ゲームデータや UModel、MOD の組み合わせを見直します。
- **Unity に BP メニューがない**　Project で `BPAvatarBuilder` を検索し、Editor スクリプトと Avatars SDK があるか確認します。Console で最初の赤いコンパイルエラーを確認してください。
- **昼光シェーダーが見つからない**　Project で `BPDaylight` を検索します。旧 PC Toon の場合は Hierarchy でアバターを選び、**Tools → BP Character Studio → 着色 → lilToon 捏脸日光** で変換できます。
- **更新と復元**　右上の「更新を確認」から更新します。前のバージョンが残っていれば「必要なツールとパス」から戻せます。更新後も元のフォルダーから起動してください。

不具合を報告する前に、ログや添付ファイルに個人情報が含まれていないか確認してください。セーブ、鍵、個人用モデル、ゲーム素材は公開しないでください。

## 謝辞とライセンス

オフラインランチャーとローカルセーブ機能を提供してくださる [epstomai さんと BPO の皆さん](https://github.com/epstomai/BPO) に感謝します。また、Studio のキャラクターを『Chill with You: Lo-Fi Story』で使えるようにしてくださった [ChillBP Launcher](https://github.com/XIAOYAO7412/ChillBP-Launcher) の開発者 [XIAOYAO7412 さん](https://github.com/XIAOYAO7412) に心より感謝します。

本ツールはプロジェクト管理者の監督のもと Codex が開発しました。独自コードは [GPL-3.0-only](../LICENSE) で公開しています。ゲーム素材や外部ソフトウェアには各権利者の利用条件が適用されます。[ライセンス表記](../NOTICE.txt)
