// 连接级完整捕获：记录每次 SSL_write 的全部字节 + 累计偏移
// {p: ssl指针, off: 该连接已写字节数, n: 本次长度, hex: 本次全部字节}
var addr = Module.findExportByName('libssl.so', 'SSL_write');
var offsets = {};

if (addr === null) {
    send({ miss: 'SSL_write' });
} else {
    Interceptor.attach(addr, {
        onEnter: function (args) {
            try {
                var key = String(args[0]);
                var len = args[2].toInt32();
                if (len <= 0) return;
                var data = Memory.readByteArray(args[1], len);
                var bytes = new Uint8Array(data);
                var hex = '';
                for (var i = 0; i < bytes.length; i++) {
                    hex += ('0' + bytes[i].toString(16)).slice(-2);
                }
                var off = offsets[key] || 0;
                offsets[key] = off + len;
                send({ p: key, off: off, n: len, hex: hex });
            } catch (e) { }
        }
    });
    send({ hooked: 'dump-full' });
}
