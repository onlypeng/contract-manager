import { session } from "./api";

// Resolve a default owning department among the departments the current user
// is allowed to assign (mirrors backend `_validate_department`).
export function defaultDepartmentOwnership(name = "", id = "") {
  const allowed = session.meta?.assignable_departments || [];
  const match = id
    ? allowed.find((d) => String(d.id) === String(id))
    : name ? allowed.find((d) => d.name === name) : null;
  if (match) return { department: match.name, department_id: match.id };
  const ownId = session.user?.department_id;
  const own = ownId ? allowed.find((d) => String(d.id) === String(ownId)) : null;
  if (own) return { department: own.name, department_id: own.id };
  const ownName = session.user?.department || "";
  const ownByName = allowed.find((d) => d.name === ownName);
  return ownByName
    ? { department: ownByName.name, department_id: ownByName.id }
    : { department: ownName, department_id: "" };
}
