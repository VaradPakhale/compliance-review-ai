// The six API calls. Every failure becomes an ApiError with a message for the officer.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status; // undefined if there was no answer
  }
}

async function call(method, path, body) {
  let response;
  try {
    response = await fetch(`/api/documents${path}`, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("The app cannot be reached. Check that it is running, then try again.");
  }
  let data;
  try {
    data = await response.json();
  } catch {
    throw new ApiError("The app's answer could not be read. Try again.", response.status);
  }
  if (!response.ok) {
    throw new ApiError([data.detail, ...(data.problems ?? [])].join(" "), response.status);
  }
  return data;
}

// The id comes from the address bar, so it could be anything.
const pathOf = (id) => `/${encodeURIComponent(id)}`;

export const listDocuments = () => call("GET", "");
export const getDocument = (id) => call("GET", pathOf(id));
export const upload = (filename, text, type, names) =>
  call("POST", "", { filename, text, document_type: type, known_names: names });
export const getPrecedents = (id) => call("GET", `${pathOf(id)}/precedents`);
export const analyze = (id, fresh) => call("POST", `${pathOf(id)}/analyze`, { fresh });
export const decide = (id, decision) => call("POST", `${pathOf(id)}/decision`, decision);
