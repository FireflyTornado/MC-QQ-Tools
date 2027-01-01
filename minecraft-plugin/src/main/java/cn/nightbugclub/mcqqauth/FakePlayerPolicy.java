package cn.nightbugclub.mcqqauth;

import java.util.Locale;

record FakePlayerPolicy(String prefix, int minId, int maxId, int digits) {
    static final FakePlayerPolicy DISABLED = new FakePlayerPolicy("", 0, 0, 0);

    boolean matches(String name) {
        if (digits == 0 || name == null || name.length() != prefix.length() + digits
                || !name.startsWith(prefix)) {
            return false;
        }
        long id = 0;
        for (int i = prefix.length(); i < name.length(); i++) {
            char c = name.charAt(i);
            if (c < '0' || c > '9') {
                return false;
            }
            id = id * 10 + (c - '0');
        }
        return id >= minId && id <= maxId;
    }

    String status() {
        if (digits == 0) {
            return "机器人豁免：已关闭";
        }
        return "机器人豁免：已启用（" + name(minId) + " ~ " + name(maxId)
                + "，共 " + (maxId - minId + 1) + " 个名称）";
    }

    private String name(int id) {
        return prefix + String.format(Locale.ROOT, "%0" + digits + "d", id);
    }
}
