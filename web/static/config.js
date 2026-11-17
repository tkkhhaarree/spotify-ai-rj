// Where the backend ("the station") runs. Empty = the same server that serves this page (local testing).
// The page is hosted on Firebase (ai-rj-demo.web.app), so it points at the Cloud Run server directly
// (not through a Firebase rewrite: songs through Firebase would count against its free data allowance).
window.RJ_API = "https://ai-rj-363873056723.asia-south1.run.app";
