# 模板库

把图标按下面结构放进来（.bmp/.png/.ppm，文件名 = 内部名），
或用校准工具从自己的截图裁剪：

    templates/
      items/item_greater_crit.bmp      # 装备，内部名 item_*
      souvenirs/弹鼓.bmp                # 纪念品，中文名或英文名
      heroes/npc_dota_hero_sniper.bmp  # 英雄头像
      digits/0.bmp ... digits/9.bmp    # 金币数字
      anchors/shop.bmp                 # 可选：场景锚点
      anchors/souvenir.bmp
      anchors/augment.bmp

校准命令见仓库 README「校准流程」。模板图片不进 git
（.gitignore 已忽略），本仓库不分发游戏图标素材。
