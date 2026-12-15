# 文件互传（Windows ↔ Debian）

> 2026-12-15 起：**关闭 SMB，改用 SCP**（Windows 主动连 Debian，方向单向，符合"Windows 不可被远程操作"）。

## 已做的清理

| 项 | 状态 |
|---|---|
| Debian `smbd`/`nmbd` | 已 stop + disable + mask，`samba` 相关包已 purge；445/139 无监听 |
| Debian `/etc/fstab` 的 `//10.66.66.1/Share` | 已删除（备份 `fstab.bak.*`） |
| Debian `/etc/samba/cred-win` | 已删除 |
| Windows 映射 `Z: \\10.66.66.2\lan` | 已断开并删除 |
| Windows 保存的 `10.66.66.2` 凭据 | 已用 `cmdkey /delete` 清除 |
| Windows SMB 入站 | 防火墙 SMB-In 规则保持禁用；SMB1 关闭（SMB2 仍开但入站被防火墙挡住） |
| 交换目录 | `/srv/lanshare`（归 mryao 所有） |

## 用法（在 Windows 上执行）

已配置 SSH 别名 `debian`（`~/.ssh/config`），无需每次带 `-i`：

```powershell
# Windows → Debian 上传
scp .\file.zip debian:/srv/lanshare/

# Debian → Windows 下载
scp debian:/srv/lanshare/file.zip .\

# 目录
scp -r .\mydir debian:/srv/lanshare/
scp -r debian:/srv/lanshare/mydir .\

# 或用 ssh 直接操作
ssh debian
ssh debian 'ls -la /srv/lanshare'
```

> 等价完整写法：`scp -i $env:USERPROFILE\.ssh\id_ed25519_javarelay file mryao@10.66.66.2:/srv/lanshare/`

## 方向说明

- **只能 Windows 发起**（push/pull）；Debian 不能主动连 Windows（这是安全设计）。
- 需要 Debian 把文件给 Windows：由 Windows 来 `scp` 拉取，或让管家用 `send_mail` 发邮件附件。
- 代码同步仍走 git（GitHub 为远端）；大文件/临时文件用 `/srv/lanshare` + scp。
- 手机/平板不在本方案内（不经 SMB）。

## 注意

- `/srv/lanshare` 对管家（agentbot/root）可读，**不要放密钥/敏感文件**；
- Windows 的 `LanmanServer`（445 监听）仍在，但入站防火墙禁用；不要把这台 Windows 的 445 暴露到任何可达网络；
- 直连网线（10.66.66.0/24）速度很快，大文件传起来很快。
