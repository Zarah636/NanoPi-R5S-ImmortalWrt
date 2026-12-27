// R5S 25.12 uses APK exclusively. Keep the web API model unchanged.
package service

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/istoreos/quickstart/backend/models"
)

const r5sDistfeeds = "/etc/apk/repositories.d/distfeeds.list"

var r5sMirrors = []models.GuideSoftSourceInfo{
	{Identity: "PKU", Name: "北京大学", URL: "https://mirrors.pku.edu.cn/immortalwrt"},
	{Identity: "NJU", Name: "南京大学", URL: "https://mirrors.nju.edu.cn/immortalwrt"},
	{Identity: "ImmortalWrt", Name: "ImmortalWrt 官方", URL: "https://downloads.immortalwrt.org"},
}

type r5sSources struct {
	path  string
	check func(context.Context, string) bool
}

func r5sByIdentity(identity string) models.GuideSoftSourceInfo {
	for _, mirror := range r5sMirrors {
		if mirror.Identity == identity {
			return mirror
		}
	}
	return models.GuideSoftSourceInfo{}
}

func (s *r5sSources) ListSources(context.Context) ([]*models.GuideSoftSourceInfo, error) {
	var list []*models.GuideSoftSourceInfo
	for _, mirror := range r5sMirrors {
		list = append(list, &mirror)
	}
	return list, nil
}

const r5sRelease = "/releases/25.12-SNAPSHOT/"
const r5sBase = r5sRelease + "packages/aarch64_generic/base/packages.adb"

// Require the complete target and feed set before touching the live file.
// Retain order, whitespace and comments, even when repairing an old /openwrt/ prefix.
func r5sFeeds(path, replacement string) (string, []byte, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", nil, err
	}
	expected := map[string]bool{"targets/rockchip/armv8/packages/packages.adb": true}
	for _, name := range []string{"base", "luci", "packages", "routing", "telephony"} {
		expected["packages/aarch64_generic/"+name+"/packages.adb"] = true
	}
	lines := strings.Split(string(data), "\n")
	var root string
	for i, line := range lines {
		entry := strings.TrimSpace(line)
		if entry == "" || strings.HasPrefix(entry, "#") {
			continue
		}
		prefix, suffix, ok := strings.Cut(entry, r5sRelease)
		u, err := url.Parse(prefix)
		if !ok || !expected[suffix] || (root != "" && root != prefix) ||
			err != nil || u.Hostname() == "" || (u.Scheme != "https" && u.Scheme != "http") ||
			u.User != nil || u.RawQuery != "" || u.Fragment != "" || strings.HasSuffix(prefix, "/") {
			return "", nil, errors.New("系统软件源格式不匹配")
		}
		root = prefix
		delete(expected, suffix)
		if replacement != "" {
			lines[i] = strings.Replace(line, prefix, replacement, 1)
		}
	}
	if len(expected) != 0 {
		return "", nil, errors.New("系统软件源不完整")
	}
	return root, []byte(strings.Join(lines, "\n")), nil
}

func (s *r5sSources) ReadCurrentSource(context.Context) (*models.GuideSoftSourceInfo, error) {
	root, _, err := r5sFeeds(s.path, "")
	if err != nil {
		return nil, err
	}
	for _, mirror := range r5sMirrors {
		if root == mirror.URL {
			return &mirror, nil
		}
	}
	return &models.GuideSoftSourceInfo{Identity: root, Name: root, URL: root}, nil
}

func (s *r5sSources) ReplaceSource(ctx context.Context, source models.GuideSoftSourceInfo) error {
	if source.URL == "" || r5sByIdentity(source.Identity) != source {
		return errors.New("未知的软件源")
	}
	if !s.check(ctx, source.URL+r5sBase) {
		return errors.New("软件源索引不可用")
	}
	info, err := os.Lstat(s.path)
	if err != nil || !info.Mode().IsRegular() {
		return errors.New("系统软件源文件异常")
	}
	current, data, err := r5sFeeds(s.path, source.URL)
	if err != nil || current == source.URL {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(s.path), ".r5s-distfeeds-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if err = f.Chmod(info.Mode().Perm()); err == nil {
		_, err = f.Write(data)
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), s.path)
}

func r5sIndexURL(path string) (string, error) {
	root, _, err := r5sFeeds(path, "")
	if err != nil {
		return "", err
	}
	return root + r5sBase, nil
}

// The widget checks reachability. Only apk update verifies signed indexes.
func r5sIndexOK(ctx context.Context, address string) bool {
	return r5sProbe(ctx, http.DefaultClient, address)
}

func r5sProbe(ctx context.Context, client *http.Client, address string) bool {
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	for attempt := 0; attempt < 3; attempt++ {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, address, nil)
		if err != nil || req.URL.Scheme != "https" {
			return false
		}
		req.Header.Set("User-Agent", "R5S-QuickStart/1")
		resp, err := client.Do(req)
		if err != nil {
			if ctx.Err() != nil {
				return false
			}
			continue
		}
		var header [16]byte
		_, readErr := io.ReadFull(resp.Body, header[:])
		status, scheme := resp.StatusCode, resp.Request.URL.Scheme
		retry := status == http.StatusTooManyRequests || status >= 500
		wait := time.Duration(attempt+1) * 500 * time.Millisecond
		if retry && resp.Header.Get("Retry-After") != "" {
			if seconds, parseErr := time.ParseDuration(resp.Header.Get("Retry-After") + "s"); parseErr == nil && seconds <= 5*time.Second {
				wait = seconds
			}
		}
		resp.Body.Close()
		if status == http.StatusOK {
			return scheme == "https" && readErr == nil && string(header[:3]) == "ADB"
		}
		if !retry || attempt == 2 {
			return false
		}
		select {
		case <-ctx.Done():
			return false
		case <-time.After(wait):
		}
	}
	return false
}
