package service

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func r5sSample(root string) string {
	const prefix = r5sRelease
	s := "# Do not edit other lists\r\n\r\n" + root + prefix + "targets/rockchip/armv8/packages/packages.adb\r\n"
	for _, name := range []string{"base", "luci", "packages", "routing", "telephony"} {
		s += " " + root + prefix + "packages/aarch64_generic/" + name + "/packages.adb\r\n"
	}
	return s
}

func TestR5SMenuAndSwitch(t *testing.T) {
	ctx := context.Background()
	api := newGuideSoftSourceService()
	list, err := api.List(ctx)
	if err != nil || len(list.SoftSourceList) != 3 {
		t.Fatalf("menu: %v %v", list, err)
	}
	s := api.reader.(*r5sSources)
	if s != api.writer || s.path != "/etc/apk/repositories.d/distfeeds.list" {
		t.Fatal("wrong service wiring")
	}
	dir := t.TempDir()
	s.path = filepath.Join(dir, "distfeeds.list")
	original := r5sSample("https://mirrors.aliyun.com/openwrt")
	for _, name := range []string{"distfeeds.list", "compat.list", "customfeeds.list"} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(original), 0600); err != nil {
			t.Fatal(err)
		}
	}
	var probe string
	s.check = func(ctx context.Context, url string) bool { probe = url; return true }
	names := []string{"北京大学", "南京大学", "ImmortalWrt 官方"}
	ids := []string{"PKU", "NJU", "ImmortalWrt"}
	roots := []string{"https://mirrors.pku.edu.cn/immortalwrt", "https://mirrors.nju.edu.cn/immortalwrt", "https://downloads.immortalwrt.org"}
	for _, i := range []int{0, 1, 2, 0, 0} {
		entry := list.SoftSourceList[i]
		if entry.Name != names[i] || entry.Identity != ids[i] || entry.URL != roots[i] {
			t.Fatalf("wrong menu entry: %+v", entry)
		}
		probe = ""
		got, err := api.Set(ctx, GuideSoftSourceInput{SoftSourceIdentity: ids[i]})
		if err != nil || *got.SoftSource != *entry {
			t.Fatalf("set/get %v: %v %v", ids[i], got, err)
		}
		want := roots[i] + r5sRelease + "packages/aarch64_generic/base/packages.adb"
		url, err := r5sIndexURL(s.path)
		if err != nil || probe != want || url != want {
			t.Fatalf("index check: %q %q %v", probe, url, err)
		}
		data, err := os.ReadFile(s.path)
		if err != nil || string(data) != r5sSample(roots[i]) {
			t.Fatalf("wrong output: %s %v", data, err)
		}
	}
	if fi, err := os.Stat(s.path); err != nil || (runtime.GOOS != "windows" && fi.Mode().Perm() != 0600) {
		t.Fatal("lost file mode")
	}
	for _, name := range []string{"compat.list", "customfeeds.list"} {
		data, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil || string(data) != original {
			t.Fatalf("%s modified", name)
		}
	}
}

func TestR5SFailureKeepsOriginal(t *testing.T) {
	api := newGuideSoftSourceService()
	s := api.reader.(*r5sSources)
	s.path = filepath.Join(t.TempDir(), "distfeeds.list")
	good := r5sSample("https://downloads.immortalwrt.org")
	for _, tc := range []struct {
		identity, content string
		online            bool
	}{
		{"Alibaba Cloud", good, true}, {"OpenWrtHttps", good, true},
		{"PKU", good, false}, {"PKU", "", true},
		{"PKU", good + good, true},
		{"PKU", strings.Replace(good, "telephony", "video", 1), true},
		{"PKU", strings.Replace(good, r5sRelease, "/releases/24.10/", 1), true},
		{"PKU", strings.ReplaceAll(good, r5sRelease, "/releases/25.12.2/"), true},
		{"PKU", strings.Replace(good, "aarch64_generic", "x86_64", 1), true},
		{"PKU", strings.Replace(good, "downloads.", "other.", 1), true},
		{"PKU", good + "custom\n", true},
		{"PKU", strings.Replace(good, "/base/", "/luci/", 1), true},
		{"PKU", strings.ReplaceAll(good, "https://", "file://"), true},
	} {
		if err := os.WriteFile(s.path, []byte(tc.content), 0600); err != nil {
			t.Fatal(err)
		}
		s.check = func(context.Context, string) bool { return tc.online }
		if _, err := api.Set(context.Background(), GuideSoftSourceInput{SoftSourceIdentity: tc.identity}); err == nil {
			t.Fatalf("accepted invalid switch %q %q", tc.identity, tc.content)
		}
		got, err := os.ReadFile(s.path)
		if err != nil || !bytes.Equal(got, []byte(tc.content)) {
			t.Fatal("failed switch changed original")
		}
		if tc.content != good {
			if _, err := r5sIndexURL(s.path); err == nil {
				t.Fatal("malformed input passed health check")
			}
		}
	}
}

func TestR5SIndexProbe(t *testing.T) {
	for _, tc := range []struct {
		status int
		body   string
		want   bool
	}{
		{200, "ADBd0123456789abcdef", true},
		{200, "ADB", false}, {200, "<html>error</html>", false},
		{404, "ADBd0123456789abcdef", false},
	} {
		server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != "GET" || r.URL.Path != r5sBase {
				t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			}
			w.WriteHeader(tc.status)
			fmt.Fprint(w, tc.body)
		}))
		ctx := context.Background()
		got := r5sProbe(ctx, server.Client(), server.URL+r5sBase)
		server.Close()
		if got != tc.want {
			t.Errorf("probe %+v returned %v", tc, got)
		}
	}
	if r5sIndexOK(context.Background(), "") {
		t.Fatal("missing URL reported healthy")
	}
	var attempts int
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		attempts++
		if attempts < 2 {
			w.Header().Set("Retry-After", "0")
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		w.WriteHeader(http.StatusOK)
		fmt.Fprint(w, "ADBd0123456789abcdef")
	}))
	if !r5sProbe(context.Background(), server.Client(), server.URL+r5sBase) || attempts != 2 {
		server.Close()
		t.Fatalf("429 retry failed, attempts=%d", attempts)
	}
	server.Close()
	server = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	if r5sProbe(context.Background(), server.Client(), server.URL+r5sBase) {
		server.Close()
		t.Fatal("repeated 429 reported healthy")
	}
	server.Close()
}
