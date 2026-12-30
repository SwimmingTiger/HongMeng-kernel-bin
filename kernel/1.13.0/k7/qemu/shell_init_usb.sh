#!/bin/busyboxhm.elf sh

B=/bin/busyboxhm.elf
P=/dev/x:/system/bin:/system/usr/bin:/vendor/bin:/vendor/usr/bin:/chip_prod/bin:/bin:/sbin:/usr/bin:/usr/sbin
export PATH=/bin:/sbin:/usr/bin:/usr/sbin:/system/bin
export PS1='MINISHELL> '
export TZ=CST-8

i=0
while [ $i -lt 10 ]; do
    [ -c /dev/tty0 ] && break
    $B sleep 1
    i=$((i+1))
done

TTY=""
for dev in /dev/tty0 /dev/ttyS0 /dev/console; do
    if [ -c "$dev" ]; then
        [ -z "$TTY" ] && TTY=$dev
    fi
done

i=0
while [ $i -lt 20 ]; do
    for a in /sys/bus/usb/devices/*/authorized; do
        [ -e "$a" ] || continue
        if [ "$(cat "$a")" = "0" ]; then
            echo 1 > "$a" 2>/dev/null
        fi
    done
    [ -b /dev/sda ] && break
    $B sleep 1
    i=$((i+1))
done

if [ -b /dev/sda ]; then
    $B mkdir -p /mnt 2>/dev/null
    i=0
    while [ $i -lt 10 ] && ! $B mount -t ext4 /dev/sda /mnt 2>/dev/null; do
        $B sleep 1; i=$((i+1))
    done
    if [ $i -lt 10 ]; then
        if [ -x /mnt/bin/busyboxhm.elf ]; then
            if [ -n "$TTY" ]; then
                /sbin/chroot /mnt /bin/busyboxhm.elf sh /init <> "$TTY" > "$TTY" 2>&1
            else
                /sbin/chroot /mnt /bin/busyboxhm.elf sh /init
            fi
        elif [ -x /mnt/system/bin/sh ] && [ -x /mnt/system/bin/init ]; then
            $B mkdir -p /mnt/proc /mnt/sys /mnt/dev 2>/dev/null
            $B mount -t proc proc /mnt/proc 2>/dev/null
            $B mount -t sysfs sys /mnt/sys 2>/dev/null
            $B mount -t devtmpfs dev /mnt/dev 2>/dev/null ||
                $B mount -t devfs dev /mnt/dev 2>/dev/null
            $B mount -t proc proc /proc 2>/dev/null
            read u _ < /proc/uptime
            for x in $(cat /proc/cmdline); do case $x in k7.hosttime=*) /sbin/chroot /mnt /bin/date -s @$(( ${x#k7.hosttime=} + ${u%%.*} ));; esac; done
            H=/mnt/dev/unix/socket/hilogInput
            $B mkdir -p ${H%/hilogInput} \
                /mnt/data/log/hilog /mnt/data/log/dict \
                /mnt/data/log/faultlog/hilog \
                /mnt/data/service/el0/public/for-all-app/hilog 2>/dev/null
            if [ ! -S "$H" ]; then
                $B env -i PATH=$P HOME=/ TERM=linux \
                    /sbin/chroot /mnt /system/bin/hilogd >/dev/null 2>&1 &
                i=0
                while [ $i -lt 100 ] && [ ! -S "$H" ]; do
                    $B sleep 0.1
                    i=$((i+1))
                done
            fi
            echo 0 0 > /mnt/proc/sys/net/ipv4/ping_group_range
            (
                i=0
                while [ $i -lt 60 ]; do
                    [ -d /mnt/sys/class/net/usb0 ] && {
                        $B sleep 2
                        ifconfig usb0 10.0.2.15 netmask 255.255.255.0 up
                        route add default gw 10.0.2.2
                        echo nameserver 10.0.2.3 >/tmp/r
                        $B mount -o bind /tmp/r /mnt/system/etc/resolv.conf
                        $B mount -o bind /tmp/r /mnt/system/lib64/platformsdk/libnetsys_client.z.so
                        break
                    }
                    $B sleep 1
                    i=$((i+1))
                done
            ) >/dev/null 2>&1 &
            $B mkdir -p /mnt/dev/x
            cat >/mnt/dev/x/param <<'EOF'
#!/bin/sh
case "$1:$2" in
get:const.product.software.version) v=$(/bin/grep "^$2=" /system/etc/param/ohos.para|/bin/head -n1); [ -n "$v" ]&&{ printf '%s\n' "${v#*=}"|/bin/sed 's/^OpenHarmony OpenHarmony-/OpenHarmony /'; exit 0; };;
get:const.*) v=$(/bin/grep -h "^$2=" /system/etc/param/*.para 2>/dev/null|/bin/head -n1); [ -n "$v" ]&&{ printf '%s\n' "${v#*=}"; exit 0; };;
esac
exec /system/bin/param "$@"
EOF
            $B chmod 755 /mnt/dev/x/param
            $B mkdir -p /mnt/storage/Users/currentUser
            if [ -n "$TTY" ]; then
                $B env -i PATH=$P HOME=/storage/Users/currentUser TERM=linux TZ=CST-8 PS1='HARMONY> ' \
                    /sbin/chroot /mnt /bin/sh <> "$TTY" > "$TTY" 2>&1
            else
                $B env -i PATH=$P HOME=/storage/Users/currentUser TERM=linux TZ=CST-8 PS1='HARMONY> ' \
                    /sbin/chroot /mnt /bin/sh
            fi
        else
            :
        fi
    fi
fi

if [ -c /dev/tty0 ]; then
    exec $B sh <> /dev/tty0 > /dev/tty0 2>&1
fi
exec $B sh
