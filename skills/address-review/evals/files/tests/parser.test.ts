import { parseRecords } from "../parser";

test("returns ids in order", () => {
  expect(parseRecords({ records: [{ id: "a" }, { id: "b" }] })).toEqual(["a", "b"]);
});

test("keeps duplicate ids", () => {
  expect(parseRecords({ records: [{ id: "a" }, { id: "a" }] })).toEqual(["a", "a"]);
});

test("handles a single record", () => {
  expect(parseRecords({ records: [{ id: "only" }] })).toEqual(["only"]);
});
