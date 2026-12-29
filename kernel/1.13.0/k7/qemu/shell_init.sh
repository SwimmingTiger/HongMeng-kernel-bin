#!/bin/busyboxhm.elf sh

export PATH=/bin:/sbin:/usr/bin:/usr/sbin:/system/bin
export PS1='MINISHELL> '

echo "MINISHELL: /etc/init.sh reached" > /dev/kmsg 2>/dev/null

# Wait up to 10 seconds for the tty device to appear.
i=0
while [ "$i" -lt 10 ]; do
    if [ -c /dev/tty0 ]; then
        break
    fi
    /bin/busyboxhm.elf sleep 1
    i=$((i + 1))
done

for dev in /dev/tty0 /dev/ttyS0 /dev/console; do
    if [ -c "$dev" ]; then
        echo "MINISHELL: found $dev" > "$dev" 2>/dev/null
    fi
done

if [ -c /dev/tty0 ]; then
    echo "MINISHELL: starting shell on /dev/tty0" > /dev/tty0
    exec /bin/busyboxhm.elf sh < /dev/tty0 > /dev/tty0 2>&1
fi
if [ -c /dev/ttyS0 ]; then
    echo "MINISHELL: starting shell on /dev/ttyS0" > /dev/ttyS0
    exec /bin/busyboxhm.elf sh < /dev/ttyS0 > /dev/ttyS0 2>&1
fi
if [ -c /dev/console ]; then
    echo "MINISHELL: starting shell on /dev/console" > /dev/console
    exec /bin/busyboxhm.elf sh < /dev/console > /dev/console 2>&1
fi

echo "MINISHELL: starting shell on inherited stdio"
exec /bin/busyboxhm.elf sh
