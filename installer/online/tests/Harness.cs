using System;
using System.IO;
using System.Threading;
using System.Web.Script.Serialization;

namespace NearMateInstaller
{
    static class Harness
    {
        static int Main(string[] args)
        {
            Console.OutputEncoding = System.Text.Encoding.UTF8;
            System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.Tls12;
            Release release = new JavaScriptSerializer().Deserialize<Release>(File.ReadAllText(args[0]));
            var cancel = new CancellationTokenSource();
            long limit = long.Parse(args[5]);
            try
            {
                var transfer = new Transfer(release, args[1], args[3], new Uri(args[2]), cancel.Token,
                    (phase, done) => {
                        if (phase.StartsWith("复用本机模型")) Console.WriteLine("reuse " + done);
                        if (limit > 0 && done >= limit) cancel.Cancel();
                    },
                    args.Length > 6 && args[6] == "models", args.Length > 7 ? args[7] : null);
                Console.WriteLine(transfer.Prepare(args[4] == "-" ? null : args[4]));
                return 0;
            }
            catch (Exception e)
            {
                Console.WriteLine(e.Message);
                return cancel.IsCancellationRequested ? 2 : 1;
            }
        }
    }
}
