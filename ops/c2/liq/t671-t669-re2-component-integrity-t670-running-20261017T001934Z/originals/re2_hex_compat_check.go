package main

import (
	"fmt"
	"regexp"
	"strings"
)

func valid(h string, bytes int) bool {
	h = strings.ToLower(h)
	return len(h) == 2+bytes*2 && regexp.MustCompile(`^0x[0-9a-f]*$`).MatchString(h)
}

func main() {
	checks := 0
	old, err := regexp.Compile(`^0x[0-9a-f]{2440}$`)
	if err == nil || !strings.Contains(err.Error(), "invalid repeat count") {
		panic(fmt.Sprintf("old RE2 pattern did not reject oversized repeat: %v %v", old, err))
	}
	checks++
	for _, n := range []int{1220, 1348, 1536} {
		good := "0x" + strings.Repeat("a", n*2)
		if !valid(good, n) || valid("0x"+strings.Repeat("a", n*2-2), n) || valid(good+"a", n) || valid("0x"+strings.Repeat("g", n*2), n) || valid("zz"+strings.Repeat("a", n*2), n) || valid("0x"+strings.Repeat("a", n*2-1)+"é", n) || !valid("0X"+strings.Repeat("A", n*2), n) {
			panic(fmt.Sprintf("fixed RE2 pattern boundary failed at %d bytes", n))
		}
		checks += 7
	}
	for _, n := range []int{0, 20, 32, 64} {
		if !valid("0x"+strings.Repeat("b", n*2), n) {
			panic(fmt.Sprintf("small boundary failed at %d bytes", n))
		}
		checks++
	}
	fmt.Printf("Go regexp (RE2 syntax): old pattern rejected: %v; fixed explicit-length pattern checks passed: %d\n", err, checks)
}
