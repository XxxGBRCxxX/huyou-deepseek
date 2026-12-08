// 抓 TLS 明文（native 层）：hook libssl.so 的 SSL_write
// 狐友的内容接口不走 Java 网络栈，但最终都走 TLS，所以这里一定能看到明文。
var target = null;

function hook() {
    var addr = Module.findExportByName('libssl.so', 'SSL_write');
    if (addr === null) { send({ miss: 'SSL_write in libssl.so' }); return; }
    target = addr;
    Interceptor.attach(addr, {
        onEnter: function (args) {
            try {
                var len = args[2].toInt32();
                if (len <= 0 || len > 400000) return;
                var data = Memory.readByteArray(args[1], Math.min(len, 12000));
                var bytes = new Uint8Array(data);
                var s = '';
                for (var i = 0; i < bytes.length; i++) {
                    var b = bytes[i];
                    s += (b >= 32 && b < 127) ? String.fromCharCode(b) : '.';
                }
                if (s.indexOf('/v7/') >= 0 || s.indexOf('/v8/') >= 0 || s.indexOf('/330000/') >= 0
                    || s.indexOf('sns.sohu.com') >= 0 || s.indexOf('/sapi/') >= 0 || s.indexOf('/v6/') >= 0) {
                    send({ ev: 'tls', len: len, data: s });
                }
            } catch (e) { }
        }
    });
    send({ hooked: 'libssl.so!SSL_write' });
}

hook();
