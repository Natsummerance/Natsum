/* gloom-workflow
description: 统计当前工作区文本文件的行数
whenToUse: 想验证文件读取与只读命令授权，无需选择模型时
args:
  path:
    type: string
    required: true
    description: 当前工作区的 UTF-8 文本文件
*/
phase("统计行数");
const counted = await world.run("wc", ["-l", String(args.path)]);
return counted.stdout.trim();
