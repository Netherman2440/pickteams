// Credential-free Android proof. Same fixture as match_view_preview.dart with
// ?count=7&long=false&scale=1&saved=true: real shell, page and edit handlers.
import 'package:flutter/material.dart';
import 'package:google_fonts/google_fonts.dart';

import '../test/fixtures/lineup_app.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  GoogleFonts.config.allowRuntimeFetching = false;
  runApp(lineupFixture(count: 7, wideRankings: true));
}
