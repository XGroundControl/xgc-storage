// Package schemafixture materializes a synthetic schema 13 database for upgrade tests.
package schemafixture

import (
	"database/sql"
	_ "embed"
	"os"
	"testing"

	_ "modernc.org/sqlite"
)

//go:embed schema13.sql
var schema13 string

// Write creates a new test database. Existing files are never overwritten.
func Write(t *testing.T, path string) {
	t.Helper()
	f, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("sqlite", path)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := db.Close(); err != nil {
			t.Error(err)
		}
	}()
	if _, err := db.ExecContext(t.Context(), schema13); err != nil {
		t.Fatal(err)
	}
}
