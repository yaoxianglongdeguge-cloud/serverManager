#!/usr/bin/env bash
# serverManager P1 安装脚本（需 root）
# 用法：sudo bash /home/mryao/install.sh
set -euo pipefail

SRC="${SRC:-/home/mryao/serverManager}"
DEST=/srv/serverManager
AGENT_USER=agentbot
PROXY_USER=smproxy
GW_USER=smgw
GROUP=sm
VENV=/opt/sm-venv

echo "==== 1/6 用户与目录 ===="
getent group "$GROUP" >/dev/null || groupadd --system "$GROUP"
getent passwd "$AGENT_USER" >/dev/null || useradd --system --home /srv/agentbox --shell /usr/sbin/nologin "$AGENT_USER"
getent passwd "$PROXY_USER" >/dev/null || useradd --system --home /var/lib/smproxy --shell /usr/sbin/nologin "$PROXY_USER"
usermod -aG "$GROUP" mryao
install -d -o "$PROXY_USER" -g "$PROXY_USER" -m 0750 /var/lib/smproxy
# 邮件网关用户（读写任务队列，不碰工作区）
getent passwd "$GW_USER" >/dev/null || useradd --system --home /var/lib/smgw --shell /usr/sbin/nologin "$GW_USER"
usermod -aG "$GROUP" "$GW_USER"
install -d -o "$GW_USER" -g "$GW_USER" -m 0750 /var/lib/smgw
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 0750 /srv/agentbox
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 0750 /srv/agentbox/work
install -d -o "$AGENT_USER" -g "$GROUP" -m 2770 /srv/agentbox/inbox
install -d -o "$AGENT_USER" -g "$GROUP" -m 2770 /srv/agentbox/outbox
install -d -o "$AGENT_USER" -g "$GROUP" -m 2750 /srv/agentbox/audit
install -d -o "$AGENT_USER" -g "$GROUP" -m 2750 /srv/agentbox/memory
install -d -o "$AGENT_USER" -g "$GROUP" -m 2770 /srv/agentbox/inbox/processed
# 让 sm 组成员（mryao）能穿过 /srv/agentbox 访问 inbox/outbox/audit
chgrp "$GROUP" /srv/agentbox
chmod 2750 /srv/agentbox

echo "==== 2/6 落地代码仓库 ===="
if [ -d "$SRC" ]; then
    rm -rf "$DEST"
    mv "$SRC" "$DEST"
fi
[ -d "$DEST/agent" ] || { echo "错误：$DEST 不是有效的仓库目录"; exit 1; }
chown -R mryao:mryao "$DEST"
chmod -R a+rX "$DEST"

echo "==== 3/6 Python venv ===="
if [ ! -x "$VENV/bin/python" ]; then
    python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q openai
"$VENV/bin/python" -c "import openai; print('openai', openai.__version__)"

echo "==== 4/6 API Key 落盘（600 root） ===="
install -d -o root -g root -m 0700 /etc/serverManager
if [ -f /home/mryao/proxy.env.staging ]; then
    install -o root -g root -m 0600 /home/mryao/proxy.env.staging /etc/serverManager/proxy.env
    shred -u /home/mryao/proxy.env.staging 2>/dev/null || rm -f /home/mryao/proxy.env.staging
fi
[ -f /etc/serverManager/proxy.env ] || { echo "错误：缺少 /etc/serverManager/proxy.env"; exit 1; }
grep -q '^DEEPSEEK_API_KEY=' /etc/serverManager/proxy.env || { echo "错误：proxy.env 缺少 DEEPSEEK_API_KEY"; exit 1; }
echo "  已配置: $(grep -c '^DEEPSEEK_API_KEY=' /etc/serverManager/proxy.env) 个 key"
# 邮件通道配置（可选）
if [ -f /home/mryao/mail.env.staging ]; then
    install -o root -g root -m 0600 /home/mryao/mail.env.staging /etc/serverManager/mail.env
    shred -u /home/mryao/mail.env.staging 2>/dev/null || rm -f /home/mryao/mail.env.staging
fi
if [ -f /etc/serverManager/mail.env ]; then
    echo "  已配置邮件通道: $(grep -c '^SM_MAIL_ADDR=' /etc/serverManager/mail.env) 个邮箱"
else
    echo "  未配置邮件通道（跳过 sm-mailgw）"
fi

echo "==== 5/6 systemd 单元 ===="
install -m 0644 "$DEST/deploy/sm-proxy.service" /etc/systemd/system/sm-proxy.service
install -m 0644 "$DEST/deploy/sm-butler.service" /etc/systemd/system/sm-butler.service
if [ -f /etc/serverManager/mail.env ]; then
    install -m 0644 "$DEST/deploy/sm-mailgw.service" /etc/systemd/system/sm-mailgw.service
fi
systemctl daemon-reload
systemctl enable sm-proxy.service sm-butler.service >/dev/null
systemctl restart sm-proxy.service
sleep 1
systemctl restart sm-butler.service
sleep 1
if [ -f /etc/serverManager/mail.env ]; then
    systemctl enable sm-mailgw.service >/dev/null
    systemctl restart sm-mailgw.service
    sleep 1
fi

echo "==== 6/6 状态 ===="
systemctl --no-pager --full status sm-proxy.service --lines=5 || true
echo "----"
systemctl --no-pager --full status sm-butler.service --lines=8 || true
echo
echo "安装完成。提交任务示例："
echo "  python3 /srv/serverManager/agent/sm_task.py \"查看系统负载并用中文总结\""
